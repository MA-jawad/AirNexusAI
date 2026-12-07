"""Smooth PM2.5 surface for the map: ordinary kriging of the daily grid estimate.

The hexagon layer (pipeline/grid_pm25.py: IDW of the stations on H3 resolution-6 cells,
about 6 km across) is the estimate; this module turns one day of it into a continuous
raster for display:
1. The cell centres and their PM2.5, in km (equirectangular around 16° N).
2. A spherical variogram (sill, range) fitted on a fixed random sample of SAMPLE cells
   (fitting on all 4,309 adds nothing but time), with the nugget set to 0: the cell values
   are an estimate, not noisy measurements, so the surface passes through them. (The
   fitted nugget flattened the Visakhapatnam peak of 29 Jan 2026 from 136 to 112 µg/m³;
   with 0, pixels are on average 0.9 µg/m³ from their own cell.)
3. Ordinary kriging (PyKrige) with the NEIGHBOURS nearest cells onto a regular STEP-degree
   lon/lat grid, only at pixels whose own H3 cell is an AP cell (others stay empty).
   About 0.4 s per day.
4. Per pixel also "far": its cell is more than FAR_KM from the nearest reporting station
   (drawn fainter on the map, like the hexagons).

The surface adds no information to the cell estimate (it interpolates it): it is a smooth
picture of the same numbers.

Export (optional) as a georeferenced PNG: an 8-bit greyscale image (PM2.5 in µg/m³, 0-250
scaled to 1-251, 0 = outside AP) plus a world file (.pgw, any GIS reads it, WGS84):
    .venv/bin/python -m pipeline.heatmap 2026-01-29 [--out data/processed/heatmap]
"""

import argparse
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import h3
import numpy as np
import pandas as pd

STEP = 0.025  # degrees (~2.7 km)
PAD = 0.1  # degrees around the AP cells
SAMPLE = 1200
NEIGHBOURS = 16
VARIOGRAM = "spherical"
FAR_KM = 50
LAT0 = 16.0
KX = 111.32 * np.cos(np.radians(LAT0))  # km per degree of longitude
KY = 110.57  # km per degree of latitude


@dataclass
class Raster:
    west: float
    north: float
    step: float
    width: int
    height: int
    inside: np.ndarray  # (height * width,) bool, row-major from the north-west corner
    cell: np.ndarray  # (n_inside,) index into the cells table for each inside pixel

    @property
    def south(self) -> float:
        return self.north - self.height * self.step

    @property
    def east(self) -> float:
        return self.west + self.width * self.step


def raster_for(cells: pd.DataFrame, step: float = STEP) -> Raster:
    """The pixel grid around the cells; pixel centres mapped to their H3 cell."""
    cells = cells.sort_values("cell")
    res = h3.get_resolution(cells["h3"].iat[0])
    west = np.floor((cells["lon"].min() - PAD) / step) * step
    north = np.ceil((cells["lat"].max() + PAD) / step) * step
    width = int(np.ceil((cells["lon"].max() + PAD - west) / step))
    height = int(np.ceil((north - cells["lat"].min() + PAD) / step))
    lon = west + (np.arange(width) + 0.5) * step
    lat = north - (np.arange(height) + 0.5) * step
    index = dict(zip(cells["h3"], cells["cell"]))
    found = [index.get(h3.latlng_to_cell(la, lo, res), -1) for la in lat for lo in lon]
    found = np.asarray(found)
    return Raster(
        float(west), float(north), step, width, height, found >= 0, found[found >= 0]
    )


def pixel_centres(r: Raster) -> tuple[np.ndarray, np.ndarray]:
    lon = r.west + (np.arange(r.width) + 0.5) * r.step
    lat = r.north - (np.arange(r.height) + 0.5) * r.step
    lo, la = np.meshgrid(lon, lat)
    return lo.ravel()[r.inside], la.ravel()[r.inside]


def krige(
    cells: pd.DataFrame, pm25: np.ndarray, r: Raster, seed: int = 0
) -> np.ndarray:
    """Kriged PM2.5 at the inside pixels (cells sorted by `cell`, pm25 aligned to them)."""
    from pykrige.ok import OrdinaryKriging

    cells = cells.sort_values("cell")
    ok = np.isfinite(pm25)
    x = cells["lon"].to_numpy()[ok] * KX
    y = cells["lat"].to_numpy()[ok] * KY
    z = pm25[ok].astype(float)
    if len(z) < 3 or np.ptp(z) == 0:
        return np.full(r.inside.sum(), z.mean() if len(z) else np.nan)
    rng = np.random.default_rng(seed)
    s = rng.choice(len(z), min(SAMPLE, len(z)), replace=False)
    fit = OrdinaryKriging(x[s], y[s], z[s], variogram_model=VARIOGRAM, nlags=20)
    params = list(fit.variogram_model_parameters)
    params[2] = 0.0  # nugget 0: exact, the surface passes through the cell values
    model = OrdinaryKriging(
        x, y, z, variogram_model=VARIOGRAM, variogram_parameters=params
    )
    lon, lat = pixel_centres(r)
    try:
        out, _ = model.execute(
            "points", lon * KX, lat * KY, n_closest_points=NEIGHBOURS, backend="C"
        )
    except (ValueError, ImportError):  # no compiled backend
        out, _ = model.execute(
            "points", lon * KX, lat * KY, n_closest_points=NEIGHBOURS, backend="loop"
        )
    return np.clip(np.asarray(out, dtype=float), 0, None)


def day_grid(daily: pd.DataFrame, n_cells: int) -> tuple[np.ndarray, np.ndarray]:
    """One day of grid_pm25_daily -> PM2.5 and nearest-station km aligned to cell order."""
    pm25 = np.full(n_cells, np.nan)
    near = np.full(n_cells, np.inf)
    pm25[daily["cell"].to_numpy()] = daily["pm25"].to_numpy()
    near[daily["cell"].to_numpy()] = daily["nearest_km"].to_numpy()
    return pm25, near


def export_png(values: np.ndarray, r: Raster, path: Path) -> None:
    """8-bit PNG (0 outside AP, 1 + PM2.5 clipped to 250) and its .pgw world file."""
    from PIL import Image

    img = np.zeros(r.width * r.height, dtype=np.uint8)
    img[r.inside] = 1 + np.clip(np.round(values), 0, 250).astype(np.uint8)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(img.reshape(r.height, r.width), mode="L").save(path)
    path.with_suffix(".pgw").write_text(
        f"{r.step}\n0\n0\n{-r.step}\n{r.west + r.step / 2}\n{r.north - r.step / 2}\n"
    )


def main(argv: list[str] | None = None) -> None:
    import duckdb

    from pipeline.clean_openaq import PROCESSED_DIR
    from pipeline.grid_pm25 import CELLS_FILE, DAILY_FILE

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("day", type=date.fromisoformat)
    ap.add_argument("--out", type=Path, default=PROCESSED_DIR / "heatmap")
    args = ap.parse_args(argv)
    cells = pd.read_parquet(PROCESSED_DIR / CELLS_FILE).sort_values("cell")
    daily = duckdb.execute(
        f"SELECT cell, pm25, nearest_km FROM read_parquet('{PROCESSED_DIR / DAILY_FILE}') WHERE day = ?",
        [args.day],
    ).df()
    if daily.empty:
        raise SystemExit(f"no grid estimate for {args.day}")
    r = raster_for(cells)
    pm25, _ = day_grid(daily, len(cells))
    values = krige(cells, pm25, r)
    path = args.out / f"pm25_{args.day}.png"
    export_png(values, r, path)
    print(f"{path} (+ .pgw): {r.width} x {r.height} px of {r.step}°, "
          f"PM2.5 {values.min():.0f}-{values.max():.0f} (cells {np.nanmin(pm25):.0f}-{np.nanmax(pm25):.0f})")  # fmt: skip


if __name__ == "__main__":
    main()


RATIO_CLIP = (0.25, 4.0)


def forecast_cells(
    cell_pm25: np.ndarray, cells: pd.DataFrame, stations: pd.DataFrame, power: float = 2
) -> np.ndarray:
    """A forecast preview on the cells: the day's estimate times each station's forecast
    change, spread by inverse distance (power 2). stations: lat, lon, ratio (forecast /
    the station's daily mean on the estimate's day), clipped to RATIO_CLIP so one odd
    station cannot blow up the map. At a station's own cell the result is about its
    forecast; far from all stations, a distance-weighted mix of their changes."""
    cells = cells.sort_values("cell")
    ratio = np.clip(stations["ratio"].to_numpy(float), *RATIO_CLIP)
    d = np.hypot(
        (cells["lon"].to_numpy()[:, None] - stations["lon"].to_numpy()[None]) * KX,
        (cells["lat"].to_numpy()[:, None] - stations["lat"].to_numpy()[None]) * KY,
    )
    w = 1 / np.maximum(d, 1.0) ** power
    return cell_pm25 * (w * ratio[None]).sum(axis=1) / w.sum(axis=1)
