"""Street-scale PM2.5 surfaces for cities with several stations (docs/routing_city.md).

Which cities: groups of at least MIN_STATIONS stations, each within GROUP_KM of another,
that reported in the last ACTIVE_DAYS days. On 17 Oct 2026 only Vijayawada qualifies (4
stations + Amaravati's Secretariat); Visakhapatnam has one station in our data, Tirupati
two (one of them up on the hill at Tirumala), so their surface would only repeat the state
one.

Surface for a day, on a STEP_DEG grid (~330 m) over the stations' box + MARGIN_KM:
    city(x) = state(x) + Σ k_s(x) r_s / (Σ k_s(x) + k0)
- state(x): the state daily estimate (data/processed/grid_pm25_daily.parquet) of x's H3 cell;
- r_s: station s's measured daily mean minus the state estimate of its cell;
- k_s(x) = 1 / (d² + D0²), k0 = 1 / TAPER_KM²: near a station the correction is about its
  own residual, beyond ~TAPER_KM it fades to the state estimate.
No road or industry term: the near-road PM2.5 increment found in the literature is about
5-10 % within ~30 m of the road (finer than the grid), and we found no sourced factor for
distance to industries (docs/routing_city.md). Routes add the busy-road effect along the
street instead.

Output: data/processed/city_surface.parquet (city, day, lat0, lon0, step, nx, ny, values as a
float32 list, row-major from the south-west, n_stations).
Run from the project root (after pipeline.grid_pm25; the hourly loop runs it):
    .venv/bin/python -m pipeline.city_surface
"""

import argparse
import json

import h3
import numpy as np
import pandas as pd

from ml import forecast_features as fb
from pipeline.clean_openaq import PROCESSED_DIR

OUT = PROCESSED_DIR / "city_surface.parquet"
STEP_DEG = 0.003
MARGIN_KM = 4.0
GROUP_KM = 15.0
MIN_STATIONS = 3
ACTIVE_DAYS = 60
DAYS = 120  # surfaces for the newest days of the state grid
MIN_HOURS = 18  # a station-day needs this many hours
D0_KM = 0.3
TAPER_KM = 3.0
H3_RES = 6
KM_LAT = 110.57


def km(lat1, lon1, lat2, lon2):
    kx = 111.32 * np.cos(np.radians((np.asarray(lat1) + np.asarray(lat2)) / 2))
    return np.hypot((np.asarray(lat1) - lat2) * KM_LAT, (np.asarray(lon1) - lon2) * kx)


def city_groups(stations: pd.DataFrame, active_since) -> dict[str, list[int]]:
    """Groups of >= MIN_STATIONS active stations chained within GROUP_KM, named after the
    city with most stations in the group."""
    st = stations[
        pd.to_datetime(stations["last_reading_utc"], utc=True) >= active_since
    ].reset_index(drop=True)
    n = len(st)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(n):
        for j in range(i + 1, n):
            if (
                km(
                    st.at[i, "latitude"],
                    st.at[i, "longitude"],
                    st.at[j, "latitude"],
                    st.at[j, "longitude"],
                )
                <= GROUP_KM
            ):
                parent[find(i)] = find(j)
    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    out = {}
    for members in groups.values():
        if len(members) < MIN_STATIONS:
            continue
        g = st.loc[members]
        out[g["city"].value_counts().index[0].lower()] = (
            g["station_id"].astype(int).tolist()
        )
    return out


def correction(lat, lon, s_lat, s_lon, resid) -> np.ndarray:
    """Σ k_s r_s / (Σ k_s + k0) at the points (lat, lon)."""
    d = km(
        np.asarray(lat)[:, None],
        np.asarray(lon)[:, None],
        np.asarray(s_lat)[None],
        np.asarray(s_lon)[None],
    )
    k = 1 / (d**2 + D0_KM**2)
    return (k * np.asarray(resid)[None]).sum(axis=1) / (k.sum(axis=1) + 1 / TAPER_KM**2)


def grid_box(lat, lon):
    pad_lat = MARGIN_KM / KM_LAT
    pad_lon = MARGIN_KM / (111.32 * np.cos(np.radians(np.mean(lat))))
    lat0, lon0 = np.min(lat) - pad_lat, np.min(lon) - pad_lon
    ny = int(np.ceil((np.max(lat) + pad_lat - lat0) / STEP_DEG))
    nx = int(np.ceil((np.max(lon) + pad_lon - lon0) / STEP_DEG))
    return round(lat0, 5), round(lon0, 5), nx, ny


def station_days(ids: list[int]) -> pd.DataFrame:
    pm = fb.hourly_pm25()
    pm = pm[pm["station_id"].isin(ids)].copy()
    pm["day"] = pm["time_utc"].dt.tz_convert("Asia/Kolkata").dt.date
    d = pm.groupby(["station_id", "day"])["pm25"].agg(["mean", "size"]).reset_index()
    return d[d["size"] >= MIN_HOURS].rename(columns={"mean": "pm25"})[
        ["station_id", "day", "pm25"]
    ]


def build(
    stations: pd.DataFrame,
    grid: pd.DataFrame,
    cells: pd.DataFrame,
    name: str,
    ids: list[int],
):
    st = stations.set_index("station_id").loc[ids]
    lat0, lon0, nx, ny = grid_box(st["latitude"], st["longitude"])
    glat = lat0 + (np.arange(ny) + 0.5) * STEP_DEG
    glon = lon0 + (np.arange(nx) + 0.5) * STEP_DEG
    LA, LO = np.meshgrid(glat, glon, indexing="ij")
    index = {c: i for i, c in enumerate(cells.sort_values("cell")["h3"])}
    fine_cell = np.array(
        [
            index.get(h3.latlng_to_cell(a, b, H3_RES), -1)
            for a, b in zip(LA.ravel(), LO.ravel())
        ]
    )
    st_cell = np.array(
        [
            index.get(h3.latlng_to_cell(a, b, H3_RES), -1)
            for a, b in zip(st["latitude"], st["longitude"])
        ]
    )
    sd = station_days(ids)
    days = sorted(grid["day"].unique())[-DAYS:]
    rows = []
    for day in days:
        g = grid[grid["day"] == day].set_index("cell")["pm25"]
        state = g.reindex(fine_cell).to_numpy(dtype=float)
        meas = (
            sd[sd["day"] == pd.Timestamp(day).date()]
            .set_index("station_id")["pm25"]
            .reindex(ids)
        )
        ok = meas.notna().to_numpy() & (st_cell >= 0)
        if ok.sum() == 0:
            continue
        st_state = g.reindex(st_cell).to_numpy(dtype=float)
        resid = meas.to_numpy() - st_state
        sel = ok & np.isfinite(resid)
        city = state + correction(LA.ravel(), LO.ravel(), st["latitude"].to_numpy()[sel],
                                  st["longitude"].to_numpy()[sel], resid[sel])  # fmt: skip
        rows.append({"city": name, "day": pd.Timestamp(day).date(), "lat0": lat0, "lon0": lon0,
                     "step": STEP_DEG, "nx": nx, "ny": ny, "n_stations": int(sel.sum()),
                     "values": np.round(city, 1).astype(np.float32).tolist()})  # fmt: skip
    return rows


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.parse_args(argv)
    stations = pd.read_parquet(PROCESSED_DIR / "stations.parquet")
    grid = pd.read_parquet(
        PROCESSED_DIR / "grid_pm25_daily.parquet", columns=["day", "cell", "pm25"]
    )
    cells = pd.read_parquet(PROCESSED_DIR / "grid_cells.parquet")
    newest = pd.to_datetime(stations["last_reading_utc"], utc=True).max()
    groups = city_groups(stations, newest - pd.Timedelta(days=ACTIVE_DAYS))
    print("cities with >= 3 stations:", json.dumps(groups))
    rows = []
    for name, ids in groups.items():
        rows += build(stations, grid, cells, name, ids)
    pd.DataFrame(rows).to_parquet(OUT, index=False)
    print(f"{len(rows)} city-days -> {OUT}")


if __name__ == "__main__":
    main()
