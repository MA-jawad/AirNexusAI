"""AP place names (English and Telugu) with their district, for matching news to places.

From the OpenStreetMap South India extract (data/raw/osm/, the routing file):
- places: nodes with place = city / town / suburb inside AP (the state outline from
  data/raw/boundaries/), with name, name:en and name:te;
- districts: administrative boundaries with admin_level = 5 inside AP, with their English
  and Telugu names; each place gets the district polygon it lies in (matplotlib's
  point-in-polygon, no extra library).

Output: data/processed/news_places.parquet: name, name_te, kind (city/town/suburb/district),
lat, lon, district. District rows let a headline that names a district match too.

Run from the project root (a few minutes, once):
    .venv/bin/python -m pipeline.gazetteer
"""

import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd
from matplotlib.path import Path as Polygon

ROOT = Path(__file__).resolve().parent.parent
OSM = next((ROOT / "data" / "raw" / "osm").glob("*.osm.pbf"), None)
BOUNDARY = (
    ROOT / "data" / "raw" / "boundaries" / "osm_andhra_pradesh_nominatim_20261009.json"
)
OUT = ROOT / "data" / "processed" / "news_places.parquet"
KINDS = ("city", "town", "suburb")

log = logging.getLogger("gazetteer")


def ap_outline() -> list[Polygon]:
    geo = json.loads(BOUNDARY.read_text())[0]["geojson"]
    polys = (
        geo["coordinates"] if geo["type"] == "MultiPolygon" else [geo["coordinates"]]
    )
    return [Polygon(np.asarray(p[0])) for p in polys]


def inside(polys: list[Polygon], lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
    pts = np.c_[lon, lat]
    return np.any([p.contains_points(pts) for p in polys], axis=0)


def read_osm():
    import osmium

    places, districts = [], []
    fp = (
        osmium.FileProcessor(str(OSM))
        .with_locations()
        .with_areas(osmium.filter.TagFilter(("admin_level", "5")))
        .with_filter(osmium.filter.KeyFilter("place", "admin_level"))
    )
    for obj in fp:
        tags = obj.tags
        if obj.is_node() and tags.get("place") in KINDS and obj.location.valid():
            places.append({
                "name": tags.get("name:en") or tags.get("name", ""), "name_te": tags.get("name:te", ""),
                "kind": tags.get("place"), "lat": obj.location.lat, "lon": obj.location.lon,
            })  # fmt: skip
        elif (
            obj.is_area()
            and tags.get("admin_level") == "5"
            and tags.get("boundary") == "administrative"
        ):
            rings = [np.array([(n.lon, n.lat) for n in r]) for r in obj.outer_rings()]
            rings = [r for r in rings if len(r) >= 4]
            if rings:
                districts.append({
                    "name": tags.get("name:en") or tags.get("name", ""), "name_te": tags.get("name:te", ""),
                    "rings": [Polygon(r) for r in rings],
                })  # fmt: skip
    return pd.DataFrame(places), districts


def clean_district(name: str) -> str:
    return name.replace(" District", "").replace(" district", "").strip()


def build() -> pd.DataFrame:
    places, districts = read_osm()
    ap = ap_outline()
    places = places[(places["name"] != "") & inside(ap, places["lon"], places["lat"])]
    # Districts of AP: those whose polygon holds a point inside AP (most of them).
    ap_districts = []
    for d in districts:
        verts = np.vstack([r.vertices for r in d["rings"]])
        c = verts.mean(axis=0)
        if inside(ap, np.array([c[0]]), np.array([c[1]]))[0]:
            ap_districts.append(d)
    places = places.assign(district="")
    for d in ap_districts:
        m = np.any(
            [r.contains_points(places[["lon", "lat"]].to_numpy()) for r in d["rings"]],
            axis=0,
        )
        places.loc[m, "district"] = clean_district(d["name"])
    rows = [places]
    for d in ap_districts:
        verts = np.vstack([r.vertices for r in d["rings"]])
        rows.append(pd.DataFrame([{
            "name": clean_district(d["name"]), "name_te": d["name_te"].replace(" జిల్లా", ""),
            "kind": "district", "lon": verts[:, 0].mean(), "lat": verts[:, 1].mean(),
            "district": clean_district(d["name"]),
        }]))  # fmt: skip
    out = pd.concat(rows, ignore_index=True).drop_duplicates(
        ["name", "kind", "district"]
    )
    return out.reset_index(drop=True)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    out = build()
    out.to_parquet(OUT, index=False)
    log.info(
        "%d places (%s), %d with a Telugu name, %d districts -> %s",
        len(out), out["kind"].value_counts().to_dict(), int((out["name_te"] != "").sum()),
        out.loc[out["kind"] == "district", "name"].nunique(), OUT.relative_to(ROOT),
    )  # fmt: skip


if __name__ == "__main__":
    main()
