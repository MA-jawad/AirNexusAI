"""Geography features of the stations and grid cells, cached in data/processed/features/.

Used by the station forecast (pipeline/forecast_xgb.py: station context) and the industries
layer (pipeline/industries.py: OSM helpers). Points are the stations and the H3 resolution-6
cells of the grid (pipeline/grid_pm25.py).

Geography (static, per point; geography()):
- lat, lon;
- elevation_m: AWS Open Data "Terrain Tiles" (Mapzen terrarium PNGs, zoom 9, ~300 m;
  SRTM/GMTED/ETOPO1). Tiles cached in data/raw/terrain/;
- dist_coast_km: to the nearest OSM natural=coastline node;
- dist_city_km, dist_town_km: to the nearest OSM place=city / place=town node;
- urban_share, industrial_share: share of the H3 cell covered by OSM landuse=residential,
  commercial, retail / landuse=industrial (each polygon's area counted in the cell of its
  centroid); *_ring: the same over the cell and its 6 neighbours (about 20 km across).
  OSM: Geofabrik South India extract (data/raw/osm/, scripts/router_setup.sh), extracted
  once by osm_layers().

Run from the project root (minutes the first time: OSM extract and tiles):
    .venv/bin/python -m ml.features
"""

import io
import math
import sys
from pathlib import Path

import h3
import httpx
import numpy as np
import pandas as pd
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
PROCESSED = ROOT / "data" / "processed"
FEATURES = PROCESSED / "features"
WEATHER_DIR = PROCESSED / "weather"
TERRAIN_DIR = ROOT / "data" / "raw" / "terrain"
OSM_FILE = ROOT / "data" / "raw" / "osm" / "southern-zone-261009.osm.pbf"
TERRAIN_URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
TERRAIN_ZOOM = 9
H3_RES = 6
EARTH_KM = 6371.0088
BBOX = (11.5, 75.5, 20.5, 86.0)  # lat/lon box of the OSM features kept (AP + margin)
URBAN = ("residential", "commercial", "retail")


def haversine_km(lat1, lon1, lat2, lon2) -> np.ndarray:
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = (
        np.sin((lat2 - lat1) / 2) ** 2
        + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * EARTH_KM * np.arcsin(np.sqrt(a))


def nearest_km(lat, lon, plat, plon, chunk: int = 2000) -> np.ndarray:
    """Distance from each (lat, lon) to the nearest of the points (plat, plon)."""
    lat, lon = np.asarray(lat, float), np.asarray(lon, float)
    out = np.empty(len(lat))
    for i in range(0, len(lat), chunk):
        d = haversine_km(
            lat[i : i + chunk, None], lon[i : i + chunk, None], plat[None], plon[None]
        )
        out[i : i + chunk] = d.min(axis=1)
    return out


# ---------------------------------------------------------------------------- points


def stations() -> pd.DataFrame:
    st = pd.read_parquet(PROCESSED / "stations.parquet")
    return st.rename(
        columns={"station_id": "id", "latitude": "lat", "longitude": "lon"}
    )[["id", "lat", "lon"]]


def cells() -> pd.DataFrame:
    """The grid cells of pipeline/grid_pm25 (id = cell index)."""
    c = pd.read_parquet(PROCESSED / "grid_cells.parquet")
    return c.rename(columns={"cell": "id"})[["id", "h3", "lat", "lon"]]


# ---------------------------------------------------------------------------- elevation


def _tile_xy(lat, lon, z):
    n = 2**z
    x = (np.asarray(lon) + 180) / 360 * n
    y = (1 - np.arcsinh(np.tan(np.radians(lat))) / math.pi) / 2 * n
    return x, y


def _tile(z: int, x: int, y: int) -> np.ndarray:
    path = TERRAIN_DIR / str(z) / str(x) / f"{y}.png"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        r = httpx.get(TERRAIN_URL.format(z=z, x=x, y=y), timeout=60)
        r.raise_for_status()
        path.write_bytes(r.content)
    a = np.asarray(
        Image.open(io.BytesIO(path.read_bytes())).convert("RGB"), dtype=float
    )
    return a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768


def elevation_m(lat, lon, z: int = TERRAIN_ZOOM) -> np.ndarray:
    x, y = _tile_xy(lat, lon, z)
    out = np.empty(len(x))
    tiles = {}
    for i, (xi, yi) in enumerate(zip(x, y)):
        key = (int(xi), int(yi))
        if key not in tiles:
            tiles[key] = _tile(z, *key)
        out[i] = tiles[key][int((yi % 1) * 256), int((xi % 1) * 256)]
    return out


# ---------------------------------------------------------------------------- OSM


def _ring_area_km2(coords: list[tuple[float, float]]) -> tuple[float, float, float]:
    """(area km², centroid lat, centroid lon) of a lon/lat ring, local flat projection."""
    a = np.asarray(coords, float)
    lat0 = a[:, 1].mean()
    x = a[:, 0] * 111.32 * math.cos(math.radians(lat0))
    y = a[:, 1] * 110.57
    area = 0.5 * abs(np.dot(x[:-1], y[1:]) - np.dot(x[1:], y[:-1]))
    return area, lat0, a[:, 0].mean()


def osm_layers(
    path: Path = OSM_FILE, out_dir: Path = FEATURES
) -> dict[str, pd.DataFrame]:
    """Places, coastline nodes and land-use polygons from the OSM extract, cached."""
    files = {k: out_dir / f"osm_{k}.parquet" for k in ("places", "coast", "landuse")}
    if all(f.exists() for f in files.values()):
        return {k: pd.read_parquet(f) for k, f in files.items()}
    import osmium

    lat_lo, lon_lo, lat_hi, lon_hi = BBOX
    inside = lambda la, lo: lat_lo <= la <= lat_hi and lon_lo <= lo <= lon_hi
    places, coast, landuse = [], [], []
    fp = (
        osmium.FileProcessor(str(path))
        .with_locations()
        .with_areas(
            osmium.filter.TagFilter(*[("landuse", v) for v in (*URBAN, "industrial")])
        )
        .with_filter(osmium.filter.KeyFilter("place", "natural", "landuse"))
    )
    for obj in fp:
        if obj.is_node():
            kind = obj.tags.get("place")
            if kind in ("city", "town") and inside(obj.location.lat, obj.location.lon):
                places.append(
                    (kind, obj.tags.get("name", ""), obj.location.lat, obj.location.lon)
                )
        elif obj.is_way():
            if obj.tags.get("natural") == "coastline":
                for n in obj.nodes:
                    if n.location.valid() and inside(n.lat, n.lon):
                        coast.append((n.lat, n.lon))
        elif obj.is_area():
            kind = obj.tags.get("landuse")
            if kind not in (*URBAN, "industrial"):
                continue
            total, clat, clon, weight = 0.0, 0.0, 0.0, 0.0
            for outer in obj.outer_rings():
                ring = [(n.lon, n.lat) for n in outer]
                if len(ring) < 4:
                    continue
                area, la, lo = _ring_area_km2(ring)
                for inner in obj.inner_rings(outer):
                    hole = [(n.lon, n.lat) for n in inner]
                    if len(hole) >= 4:
                        area -= _ring_area_km2(hole)[0]
                total += area
                clat, clon, weight = clat + la * area, clon + lo * area, weight + area
            if weight > 0 and inside(clat / weight, clon / weight):
                landuse.append((kind, max(total, 0.0), clat / weight, clon / weight))
    out = {
        "places": pd.DataFrame(places, columns=["kind", "name", "lat", "lon"]),
        "coast": pd.DataFrame(coast, columns=["lat", "lon"]).drop_duplicates(),
        "landuse": pd.DataFrame(landuse, columns=["kind", "area_km2", "lat", "lon"]),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    for k, df in out.items():
        df.to_parquet(files[k], index=False)
    return out


def landuse_shares(points: pd.DataFrame, landuse: pd.DataFrame) -> pd.DataFrame:
    """urban/industrial share of each point's H3 cell, and of the cell + its neighbours."""
    lu = landuse.assign(
        cell=[
            h3.latlng_to_cell(la, lo, H3_RES)
            for la, lo in zip(landuse["lat"], landuse["lon"])
        ],
        group=np.where(landuse["kind"] == "industrial", "industrial", "urban"),
    )
    per_cell = lu.groupby(["cell", "group"])["area_km2"].sum().unstack(fill_value=0.0)
    per_cell = per_cell.reindex(columns=["urban", "industrial"], fill_value=0.0)
    cell_km2 = h3.average_hexagon_area(H3_RES, unit="km^2")
    rows = []
    for la, lo in zip(points["lat"], points["lon"]):
        c = h3.latlng_to_cell(la, lo, H3_RES)
        ring = h3.grid_disk(c, 1)
        own = per_cell.reindex([c]).fillna(0.0).iloc[0]
        around = per_cell.reindex(ring).fillna(0.0).sum()
        rows.append(
            (
                min(own["urban"] / cell_km2, 1.0),
                min(own["industrial"] / cell_km2, 1.0),
                min(around["urban"] / (cell_km2 * len(ring)), 1.0),
                min(around["industrial"] / (cell_km2 * len(ring)), 1.0),
            )
        )
    return pd.DataFrame(
        rows,
        columns=[
            "urban_share",
            "industrial_share",
            "urban_share_ring",
            "industrial_share_ring",
        ],
        index=points.index,
    )


def geography(
    points: pd.DataFrame, osm: dict[str, pd.DataFrame] | None = None
) -> pd.DataFrame:
    """Static features of points (id, lat, lon)."""
    osm = osm or osm_layers()
    places, coast = osm["places"], osm["coast"]
    out = points[["id", "lat", "lon"]].copy()
    out["elevation_m"] = elevation_m(points["lat"], points["lon"])
    out["dist_coast_km"] = nearest_km(points["lat"], points["lon"], coast["lat"].to_numpy(),
                                      coast["lon"].to_numpy())  # fmt: skip
    for kind in ("city", "town"):
        p = places[places["kind"] == kind]
        out[f"dist_{kind}_km"] = nearest_km(points["lat"], points["lon"], p["lat"].to_numpy(),
                                            p["lon"].to_numpy())  # fmt: skip
    return out.join(landuse_shares(points, osm["landuse"]))


def main() -> None:
    FEATURES.mkdir(parents=True, exist_ok=True)
    osm = osm_layers()
    print({k: len(v) for k, v in osm.items()})
    for name, points in (("station", stations()), ("cell", cells())):
        g = geography(points, osm)
        g.to_parquet(FEATURES / f"{name}_geography.parquet", index=False)
        print(name, g.describe().T[["mean", "min", "max"]].round(2).to_string())


if __name__ == "__main__":
    sys.exit(main())
