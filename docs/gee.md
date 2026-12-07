# Satellite columns from Google Earth Engine (11 Oct 2026)

`pipeline/gee.py` averages four daily satellite products over our 4,309 AP grid cells (H3
resolution 6).

| Product | Collection (band) | Unit | Pixel |
|---|---|---|---|
| `no2` | Sentinel-5P TROPOMI `COPERNICUS/S5P/OFFL/L3_NO2` (`tropospheric_NO2_column_number_density`) | µmol/m² | ~5.5 km |
| `so2` | Sentinel-5P `COPERNICUS/S5P/OFFL/L3_SO2` (`SO2_column_number_density`) | µmol/m² | ~5.5 km |
| `co` | Sentinel-5P `COPERNICUS/S5P/OFFL/L3_CO` (`CO_column_number_density`) | mmol/m² | ~5.5 km |
| `aod` | MODIS MAIAC `MODIS/061/MCD19A2_GRANULES` (`Optical_Depth_055` × 0.001) | – | 1 km |

**How each day is reduced:**
- the images of the UTC day are averaged (the satellites pass at ~13:30 local time);
- then `reduceRegions` takes the mean over each cell;
- Sentinel-5P's offline products lag a few days, so for newer days the near-real-time
  (`NRTI`) collections are used.

**Storage:**
- **Raw:** each answer is saved in `data/raw/gee/`.
- **Table:** `data/processed/satellite.parquet`: date, cell, lat, lon, product, value, unit,
  source, collection.
- Cells without a value (clouds, no pass) are left out.

**API:** `GET /api/v1/satellite?date=YYYY-MM-DD&product=no2|so2|co|aod` returns a GeoJSON
FeatureCollection of the cells.
- Properties: date, product, value, source.
- The collection also carries the unit, the 2nd and 98th percentiles for the colour scale,
  and the days available.

**Map:** **"Satellite data"** (off by default) with a product menu. The cells are drawn
see-through, light to dark purple from the day's 2nd to 98th percentile.

## Data held (20 Oct 2026)

- **History:** 1 Jan 2025 – 11 Oct 2026 for all four products (backfill of 12 Oct, 649 days, about 7 million cell values), then the daily update.
- **Daily update** (since 20 Oct 2026): `pipeline.gee --daily` runs in the hourly live loop, at most once every 20 h.
  - **Which days:** the last 12 UTC days. Product-days the table lacks are fetched (the products arrive 1–3 days late).
  - **Upgrades:** Sentinel-5P days that so far have only near-real-time (NRTI) values are fetched again, so the final offline (OFFL) values replace them once published.
  - **Log:** `data/logs/gee.log`; outcome in `data/logs/gee_status.json`.
- **Watchdog** (`docs/operations.md`) alerts you on Telegram when:
  - the login has expired;
  - the newest AOD/NO₂/CO day is more than 5 days old.
- **Share of cell-days with a value** (same day / within 3 days): AOD 50 % / 78 %, NO₂ 64 % / 88 %, CO 73 % / 96 %. AOD drops to 14 % of cells in July (monsoon clouds).
- **Use:** the map's satellite layer (NO₂, SO₂, CO, aerosol optical depth).

## Login

Two ways; the code uses the first that exists.

### A. Service account (recommended: no weekly login)

A service account is a robot Google account of the Cloud project, with a key file instead
of a password. It doesn't expire like your login. **What to click** (about 5 minutes):

1. **Open the service accounts page:** https://console.cloud.google.com/iam-admin/serviceaccounts. At the top, pick the project **ap-air-quality**, the one Earth Engine uses.
2. **Create the account:**
   - Click **+ Create service account**.
   - **Name:** `ap-air-gee` (the ID fills in by itself). Click **Create and continue**.
3. **Give it two roles** (under "Grant this service account access to project"):
   - In **Select a role**, type `Earth Engine`, choose **Earth Engine Resource Viewer**.
   - Click **+ Add another role**, type `Service Usage`, choose **Service Usage Consumer**.
   - Click **Continue**, then **Done**.
4. **Make a key:**
   - In the list, click the new account's e-mail (`ap-air-gee@…`).
   - Open the **Keys** tab. Click **Add key → Create new key → JSON → Create**.
   - A `.json` file downloads to your computer.
   - If Google says *"Service account key creation is disabled"* (an organisation policy), stop there and ask the project's Google Cloud admin. Don't change the policy.
5. **Put the key on the server:**
   - Copy the file into the project as `.secrets/gee-service-account.json`.
   - Then, in a terminal in the project: `chmod 600 .secrets/gee-service-account.json`.
   - `.secrets/` is ignored by git, and the code never prints the key.
6. **Check:** `.venv/bin/python -m pipeline.gee --check` should say "Earth Engine login works (service account)". From then on the daily update uses the key.
7. **Treat the key like a password:** don't e-mail or share it. To revoke it: the Keys tab → delete. A new key works the same way.

### B. Your own login (expires about weekly)

The token is in `.secrets/gee-home/` (ignored by git). Until the service account is ready,
this one is used, and the watchdog alerts you when it expires.
1. In `.env`, add `GEE_PROJECT_ID=` followed by the Cloud project ID. It is
   `ap-air-quality` if that is the ID shown in the Cloud console; the code also defaults to
   it.
2. In your terminal on the server, from the project root:
   ```bash
   HOME=$PWD/.secrets/gee-home .venv/bin/earthengine authenticate --auth_mode=notebook
   ```
   It prints a link. Open it, sign in with the account that owns the Earth Engine project,
   allow access, and paste the code back. With `HOME=…`, the token is written inside the
   project (`.secrets/`, ignored by git), not in your home folder. `--auth_mode=localhost`
   also works with the browser on the server.
3. Fetch days, e.g.:
   ```bash
   .venv/bin/python -m pipeline.gee --daily --force        # the last 12 days
   .venv/bin/python -m pipeline.gee --start 2026-01-25 --end 2026-02-02
   ```
   About 4 requests per day. Each sends the 4,309 cell outlines and gets one mean per cell.

## First load (11 Oct 2026)

The first test period was 12 Sep – 11 Oct 2026 and 25 Jan – 2 Feb 2026.

| Product | Days | Median | 98th percentile |
|---|---|---|---|
| NO₂ (µmol/m²) | 38 | 23.8 | 73.5 |
| SO₂ (µmol/m²) | 37 | 30.8 | 431 (noisy, see below) |
| CO (mmol/m²) | 39 | 38.1 | 49.9 |
| AOD | 35 | 0.64 | 1.70 |

**29 Jan 2026 (winter):**
- **AOD:** a median of 1.20, about twice the overall median, thickest over the
  Krishna–Godavari delta.
- **NO₂:** highest over Visakhapatnam and Vijayawada, and along a line south-west of
  Proddatur (the Rayalaseema thermal power plant and cement belt).


## Renewing the login (about once a week)

**The problem:** the Earth Engine login does not last: here it expired after about a week.
- **How it shows:** `pipeline.gee` stops with "The Earth Engine login has expired".
- **In the log:** `data/logs/gee.log` shows `invalid_grant` / `RefreshError`.
- **On the map:** nothing changes; it keeps the data already fetched.

**To renew,** run the login again in your terminal on the server, from the project root.
`--force` replaces the old token:

```bash
HOME=$PWD/.secrets/gee-home .venv/bin/earthengine authenticate --auth_mode=notebook --force
```

**After renewing,** the next daily update fetches the missed days (up to 12 back). To fetch
them now: `.venv/bin/python -m pipeline.gee --daily --force`. The service account (A above)
avoids all this.

**Project:** `GEE_PROJECT_ID` in `.env` is optional. While it still has the `.env.example`
placeholder, the pipeline uses the project stored with the login (it reports itself as
project 604415730411, the number of `ap-air-quality`), else `ap-air-quality`.

## Caveats

1. **Columns, not ground level.** Sentinel-5P measures the whole atmosphere (troposphere for
   NO2), in mol per m² of ground. Surface concentrations also depend on the mixing height.
   AOD is the light extinction by all aerosols in the column. Both are proxies, useful as
   model features next to the boundary layer height, not as PM2.5 or NO2 readings.
2. **Clouds:** in the monsoon (June–September) many cells have no value for days.
   Sentinel-5P's quality filtering is built into these L3 collections; MAIAC AOD is only
   retrieved where it is clear.
3. **SO2 is noisy** at these levels: single days are mostly noise outside the big point
   sources (thermal power plants). Monthly means are more telling.
4. **Use:** shown as a map layer only; gaps (clouds, no overpass) are left empty, never
   filled in.
