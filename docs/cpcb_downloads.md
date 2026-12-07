# CPCB portal downloads and the merged station history

Station files downloaded by hand from the CPCB CCR portal (`data/raw/cpcb_manual/`; its
robots.txt forbids automated access). The files are only read, never changed. They are
**merged with the OpenAQ archive into the main station history**
(`data/processed/readings.parquet` and `hourly.parquet`, by `pipeline/clean_history.py`):
- merge rule approved and applied on 10 Oct 2026 (section 6);
- CPCB site 5666's 2022–24 data merged into Vaikuntapuram on 11 Oct 2026, after the check
  in section 7.

Reproduce:

```bash
.venv/bin/python -m pipeline.cpcb_manual    # ~45 s: inventory + readings + cleaned hourly -> data/processed/cpcb/
.venv/bin/python -m pipeline.clean_history  # ~45 s: OpenAQ + CPCB merged -> data/processed/readings, hourly, stations
.venv/bin/python -m pipeline.clean_openaq   # ~10 s: OpenAQ alone -> data/processed/openaq/ (for the comparison)
.venv/bin/python -m pipeline.cpcb_compare   # ~5 s: cross-check vs OpenAQ -> data/reports/cpcb_*.csv
```

## Summary

**The merged history** (11 Oct 2026):

| | OpenAQ archive alone | Merged (CPCB files + OpenAQ) |
|---|---|---|
| Stations | 20 | 20 (18 have CPCB files) |
| First data | Apr 2018 | Jun 2016 (Tirumala, Visakhapatnam) |
| 15-min readings | 6.7 M | 37.8 M |
| Valid PM2.5 station-hours | 214,230 | 486,152 (2.3×) |
| Station-hours with an AQI | 199,739 | 482,525 |
| Nov 2022 – Jan 2025 | no data at all | 11 stations, 35–94 % of hours |

**What we found in the files:**
- **89 files, 18 stations, 2016–2026, all 15-minute data in one CPCB format.**
  - None are browser copies, non-15M, non-CPCB or from a site outside our OpenAQ list.
  - 15 files are completely empty (years before a station existed).
  - Not downloaded or not on the portal: Nellore (none on the portal), PWD Grounds
    Vijayawada (OpenAQ 2018–20), and **Tirumala 2017–2024**.
- **Where both sources have a reading, they are the same data** (75 % identical). The rest
  is three known faults, all handled by the merge:
  - OpenAQ 15 min late in two periods (26 Mar – 31 Oct 2022, 25 Jun – 27 Aug 2026);
  - CPCB's export cutting values to whole numbers from 1 Jan to 15 May 2026;
  - OpenAQ's broken first month (Mar–Apr 2018).

  0.07 % of readings differ in other ways.
- **The units question is settled.** For the same reading, OpenAQ's "ppb" values for NO,
  NO2, SO2 and CO are exactly CPCB's µg/m³ (CO: mg/m³). The old OpenAQ CO is µg/m³ (×1000).
  **NOx is ppb in CPCB** (it equals NO + NO2 converted to ppb); OpenAQ's NOx is the same
  number ÷ 1000.
- **A timestamp marks the START of its 15 minutes** (settled with CPCB's 1-hour file, 10 Oct
  evening): CPCB's hourly value for hh:00 is the mean of the readings stamped hh:00–hh:45.
  OpenAQ copies the same stamps.
- **CPCB adds more than the whole OpenAQ archive:** about 272,000 valid PM2.5 station-hours.
  - It fills the **Nov 2022 – Jan 2025 gap**, the gaps in 2018–22, and 2016–17 for four
    stations.
  - Stations start earlier than OpenAQ shows, e.g. Chittoor and Vaikuntapuram in Nov 2022
    (OpenAQ: Feb 2025).

**How they are merged** (section 6), at the 15-min reading level:
- **CPCB wins on overlap**, except from 1 Jan to 15 May 2026, where OpenAQ wins (full
  precision). In that window, CPCB-only CO, wind speed, rain and BTX are invalid: cutting
  to whole numbers biases them low by 37–89 %.
- **OpenAQ's two late periods are shifted back 15 min.**
- **OpenAQ-only data is kept:** Tirumala 2018–22, PWD Grounds, Nellore, after 30 Sep 2026
  and the live feed.

**Site 5666 (section 7):** CPCB's "Vaikuntapuram" files from Nov 2022 could have been the old
Tirumala station under a new name. Pressure, temperature, wind, the daily cycle and the
monsoon level all say Vaikuntapuram, in Tirupati town. **Decision (11 Oct 2026): merged into
Vaikuntapuram (3409373)**, adding 13,467 valid PM2.5 hours (15 Nov 2022 – Dec 2024).
Tirumala has no data for 2023–24 anywhere; that is a real gap.

## 1. Inventory

From `data/processed/cpcb/inventory.csv`. "Rows" counts 15-min rows; "Data" is the first
and last row with any pollutant value; "PM2.5 %" is the share of rows with a PM2.5 value.
Two export styles exist with the same columns. 13 files (both 2016 files and all of 2024)
use CRLF line ends, empty fields for missing values and one decimal; the others use LF,
"NA" and two decimals.

**Flags:**
- **Duplicates / "(1)" copies:** none. No two files have the same data.
- **Non-15M files:** none. **Non-CPCB files:** none.
- **Sites not in our OpenAQ list:** none. All 18 CPCB sites map to an OpenAQ station
  (`SITES` in `pipeline/cpcb_manual.py`), and the cross-check confirms each mapping with
  identical readings.
- **Empty (every value NA), 15 files:**
  - Anantapur 2017–2021;
  - Chittoor and Vaikuntapuram 2017, 2018;
  - Kanuru and Kadapa 2017, 2018, 2022.
- **Partial:** the 2026 files end on 30 Sep 2026 (the download date). Each station's first
  year starts mid-year, when the station started (table). Visakhapatnam's 2017 file itself
  starts on 1 Jul. Kanuru stops on 3 Aug 2026 and Srikakulam on 6 Sep 2026, as in OpenAQ.
- **Missing years worth a look on the portal:**
  - **Tirumala (site 258) 2017–2024:** OpenAQ has 2018–22 for this station, so the portal
    should too.
  - **PWD Grounds Vijayawada:** OpenAQ has 2018–20.
  - Chittoor, Vaikuntapuram, Kanuru and Kadapa 2019–2021 were not downloaded, but their
    2017/18/22 files are empty or start in Nov 2022, so those years are probably empty too.

| Station (our ID) | CPCB site | Year | Freq | Rows | File first → last (IST) | Data from → to | PM2.5 % | Notes |
|---|---|---|---|---|---|---|---|---|
| Amaravati · Secretariat (5408) | 1406 | 2017 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 24 Nov → 31 Dec | 9.4 | data starts 24 Nov; PM2.5 in 9 % of rows |
| Amaravati · Secretariat (5408) | 1406 | 2018 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 77.2 |  |
| Amaravati · Secretariat (5408) | 1406 | 2019 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 75.8 |  |
| Amaravati · Secretariat (5408) | 1406 | 2020 | 15M | 35,136 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 75.6 |  |
| Amaravati · Secretariat (5408) | 1406 | 2021 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 90.9 |  |
| Amaravati · Secretariat (5408) | 1406 | 2022 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 87.8 |  |
| Amaravati · Secretariat (5408) | 1406 | 2023 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 83.7 |  |
| Amaravati · Secretariat (5408) | 1406 | 2024 | 15M | 35,136 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 87.1 |  |
| Amaravati · Secretariat (5408) | 1406 | 2025 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 88.6 |  |
| Amaravati · Secretariat (5408) | 1406 | 2026 | 15M | 26,208 | 01 Jan 00:00 → 30 Sep 23:45 | 01 Jan → 30 Sep | 84.8 | file ends 30 Sep 2026 |
| Rajamahendravaram · Anam Kala Kendram (5609) | 1399 | 2017 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 05 Sep → 31 Dec | 27.8 | data starts 05 Sep; PM2.5 in 28 % of rows |
| Rajamahendravaram · Anam Kala Kendram (5609) | 1399 | 2018 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 88.9 |  |
| Rajamahendravaram · Anam Kala Kendram (5609) | 1399 | 2019 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 94.9 |  |
| Rajamahendravaram · Anam Kala Kendram (5609) | 1399 | 2020 | 15M | 35,136 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 78.1 |  |
| Rajamahendravaram · Anam Kala Kendram (5609) | 1399 | 2021 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 93.8 |  |
| Rajamahendravaram · Anam Kala Kendram (5609) | 1399 | 2022 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 93.6 |  |
| Rajamahendravaram · Anam Kala Kendram (5609) | 1399 | 2023 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 89.2 |  |
| Rajamahendravaram · Anam Kala Kendram (5609) | 1399 | 2024 | 15M | 35,136 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 92.9 |  |
| Rajamahendravaram · Anam Kala Kendram (5609) | 1399 | 2025 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 96.9 |  |
| Rajamahendravaram · Anam Kala Kendram (5609) | 1399 | 2026 | 15M | 26,208 | 01 Jan 00:00 → 30 Sep 23:45 | 01 Jan → 30 Sep | 88.4 | file ends 30 Sep 2026 |
| Visakhapatnam · GVM Corporation (5628) | 260 | 2016 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jul → 31 Dec | 39.9 | data starts 01 Jul; PM2.5 in 40 % of rows |
| Visakhapatnam · GVM Corporation (5628) | 260 | 2017 | 15M | 17,664 | 01 Jul 00:00 → 31 Dec 23:45 | 01 Jul → 31 Dec | 70.4 | file starts 01 Jul 2017; data starts 01 Jul |
| Visakhapatnam · GVM Corporation (5628) | 260 | 2018 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 74.6 |  |
| Visakhapatnam · GVM Corporation (5628) | 260 | 2019 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 78.9 |  |
| Visakhapatnam · GVM Corporation (5628) | 260 | 2020 | 15M | 35,136 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 80.8 |  |
| Visakhapatnam · GVM Corporation (5628) | 260 | 2021 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 83.8 |  |
| Visakhapatnam · GVM Corporation (5628) | 260 | 2022 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 86.1 |  |
| Visakhapatnam · GVM Corporation (5628) | 260 | 2023 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 80.8 |  |
| Visakhapatnam · GVM Corporation (5628) | 260 | 2024 | 15M | 35,136 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 82.2 |  |
| Visakhapatnam · GVM Corporation (5628) | 260 | 2025 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 95.7 |  |
| Visakhapatnam · GVM Corporation (5628) | 260 | 2026 | 15M | 26,208 | 01 Jan 00:00 → 30 Sep 23:45 | 01 Jan → 30 Sep | 92.4 | file ends 30 Sep 2026 |
| Tirupati · Tirumala (5649) | 258 | 2016 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 23 Jun → 31 Dec | 42.2 | data starts 23 Jun; PM2.5 in 42 % of rows |
| Tirupati · Tirumala (5649) | 258 | 2025 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 91.7 |  |
| Tirupati · Tirumala (5649) | 258 | 2026 | 15M | 26,208 | 01 Jan 00:00 → 30 Sep 23:45 | 01 Jan → 30 Sep | 93.4 | file ends 30 Sep 2026 |
| Anantapur · Gulzarpet (358456) | 5632 | 2017 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | – | 0 | empty: every value NA |
| Anantapur · Gulzarpet (358456) | 5632 | 2018 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | – | 0 | empty: every value NA |
| Anantapur · Gulzarpet (358456) | 5632 | 2019 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | – | 0 | empty: every value NA |
| Anantapur · Gulzarpet (358456) | 5632 | 2020 | 15M | 35,136 | 01 Jan 00:00 → 31 Dec 23:45 | – | 0 | empty: every value NA |
| Anantapur · Gulzarpet (358456) | 5632 | 2021 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | – | 0 | empty: every value NA |
| Anantapur · Gulzarpet (358456) | 5632 | 2022 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 17 Aug → 31 Dec | 34.3 | data starts 17 Aug; PM2.5 in 34 % of rows |
| Anantapur · Gulzarpet (358456) | 5632 | 2023 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 87 |  |
| Anantapur · Gulzarpet (358456) | 5632 | 2024 | 15M | 35,136 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 76.9 |  |
| Anantapur · Gulzarpet (358456) | 5632 | 2025 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 84.2 |  |
| Anantapur · Gulzarpet (358456) | 5632 | 2026 | 15M | 26,208 | 01 Jan 00:00 → 30 Sep 23:45 | 01 Jan → 30 Sep | 84.5 | file ends 30 Sep 2026 |
| Chittoor · Gangineni Cheruvu (3409372) | 5665 | 2017 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | – | 0 | empty: every value NA |
| Chittoor · Gangineni Cheruvu (3409372) | 5665 | 2018 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | – | 0 | empty: every value NA |
| Chittoor · Gangineni Cheruvu (3409372) | 5665 | 2022 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 21 Nov → 31 Dec | 6.6 | data starts 21 Nov; PM2.5 in 7 % of rows |
| Chittoor · Gangineni Cheruvu (3409372) | 5665 | 2023 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 96.7 |  |
| Chittoor · Gangineni Cheruvu (3409372) | 5665 | 2024 | 15M | 35,136 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 75.4 |  |
| Chittoor · Gangineni Cheruvu (3409372) | 5665 | 2025 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 02 Jan → 31 Dec | 86 |  |
| Chittoor · Gangineni Cheruvu (3409372) | 5665 | 2026 | 15M | 26,208 | 01 Jan 00:00 → 30 Sep 23:45 | 01 Jan → 30 Sep | 83.8 | file ends 30 Sep 2026 |
| Tirupathi · Vaikuntapuram (3409373) | 5666 | 2017 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | – | 0 | empty: every value NA |
| Tirupathi · Vaikuntapuram (3409373) | 5666 | 2018 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | – | 0 | empty: every value NA |
| Tirupathi · Vaikuntapuram (3409373) | 5666 | 2022 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 15 Nov → 31 Dec | 12.7 | data starts 15 Nov; PM2.5 in 13 % of rows |
| Tirupathi · Vaikuntapuram (3409373) | 5666 | 2023 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 76.9 |  |
| Tirupathi · Vaikuntapuram (3409373) | 5666 | 2024 | 15M | 35,136 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 68.5 |  |
| Tirupathi · Vaikuntapuram (3409373) | 5666 | 2025 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 72.5 |  |
| Tirupathi · Vaikuntapuram (3409373) | 5666 | 2026 | 15M | 26,208 | 01 Jan 00:00 → 30 Sep 23:45 | 01 Jan → 30 Sep | 85.5 | file ends 30 Sep 2026 |
| Vijayawada · Kanuru (3409392) | 5685 | 2017 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | – | 0 | empty: every value NA |
| Vijayawada · Kanuru (3409392) | 5685 | 2018 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | – | 0 | empty: every value NA |
| Vijayawada · Kanuru (3409392) | 5685 | 2022 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | – | 0 | empty: every value NA |
| Vijayawada · Kanuru (3409392) | 5685 | 2023 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 20 Jan → 31 Dec | 63.9 |  |
| Vijayawada · Kanuru (3409392) | 5685 | 2024 | 15M | 35,136 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 78.6 |  |
| Vijayawada · Kanuru (3409392) | 5685 | 2025 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 46 | PM2.5 in 46 % of rows |
| Vijayawada · Kanuru (3409392) | 5685 | 2026 | 15M | 26,208 | 01 Jan 00:00 → 30 Sep 23:45 | 01 Jan → 03 Aug | 64.6 | file ends 30 Sep 2026; data ends 03 Aug |
| Kadapa · Yerramukkapalli (3409400) | 5693 | 2017 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | – | 0 | empty: every value NA |
| Kadapa · Yerramukkapalli (3409400) | 5693 | 2018 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | – | 0 | empty: every value NA |
| Kadapa · Yerramukkapalli (3409400) | 5693 | 2022 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | – | 0 | empty: every value NA |
| Kadapa · Yerramukkapalli (3409400) | 5693 | 2023 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 24 Jan → 30 Dec | 78 |  |
| Kadapa · Yerramukkapalli (3409400) | 5693 | 2024 | 15M | 35,136 | 01 Jan 00:00 → 31 Dec 23:45 | 02 Jan → 31 Dec | 74.4 |  |
| Kadapa · Yerramukkapalli (3409400) | 5693 | 2025 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 86.7 |  |
| Kadapa · Yerramukkapalli (3409400) | 5693 | 2026 | 15M | 26,208 | 01 Jan 00:00 → 30 Sep 23:45 | 01 Jan → 30 Sep | 87.8 | file ends 30 Sep 2026 |
| Vijayawada · HB Colony (3409492) | 5848 | 2023 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Sep → 31 Dec | 31.6 | data starts 01 Sep; PM2.5 in 32 % of rows |
| Vijayawada · HB Colony (3409492) | 5848 | 2024 | 15M | 35,136 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 92.2 |  |
| Vijayawada · HB Colony (3409492) | 5848 | 2025 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 96.3 |  |
| Vijayawada · HB Colony (3409492) | 5848 | 2026 | 15M | 26,208 | 01 Jan 00:00 → 30 Sep 23:45 | 01 Jan → 30 Sep | 92.6 | file ends 30 Sep 2026 |
| Vijayawada · Rajiv Gandhi Park (3409493) | 5849 | 2023 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 31 Aug → 31 Dec | 32.3 | data starts 31 Aug; PM2.5 in 32 % of rows |
| Vijayawada · Rajiv Gandhi Park (3409493) | 5849 | 2024 | 15M | 35,136 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 93.3 |  |
| Vijayawada · Rajiv Gandhi Park (3409493) | 5849 | 2025 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 94.6 |  |
| Vijayawada · Rajiv Gandhi Park (3409493) | 5849 | 2026 | 15M | 26,208 | 01 Jan 00:00 → 30 Sep 23:45 | 01 Jan → 30 Sep | 73.5 | file ends 30 Sep 2026 |
| Vijayawada · Rajiv Nagar (3409518) | 5981 | 2024 | 15M | 35,136 | 01 Jan 00:00 → 31 Dec 23:45 | 31 Jan → 31 Dec | 75.5 |  |
| Vijayawada · Rajiv Nagar (3409518) | 5981 | 2025 | 15M | 35,040 | 01 Jan 00:00 → 31 Dec 23:45 | 01 Jan → 31 Dec | 66.4 |  |
| Vijayawada · Rajiv Nagar (3409518) | 5981 | 2026 | 15M | 26,208 | 01 Jan 00:00 → 30 Sep 23:45 | 01 Jan → 30 Sep | 89.3 | file ends 30 Sep 2026 |
| Guntur · Rajendra Nagar North (6267806) | 6084 | 2026 | 15M | 26,208 | 01 Jan 00:00 → 30 Sep 23:45 | 11 Mar → 30 Sep | 70.1 | file ends 30 Sep 2026; data starts 11 Mar |
| Machilipatnam · Srinivas Nagar Colony (6267807) | 6085 | 2026 | 15M | 26,208 | 01 Jan 00:00 → 30 Sep 23:45 | 11 Mar → 30 Sep | 68 | file ends 30 Sep 2026; data starts 11 Mar |
| Eluru · District Court (6267808) | 6086 | 2026 | 15M | 26,208 | 01 Jan 00:00 → 30 Sep 23:45 | 11 Mar → 30 Sep | 70.6 | file ends 30 Sep 2026; data starts 11 Mar |
| Kurnool · Sita Rama Nagar (6425298) | 100387 | 2026 | 15M | 26,208 | 01 Jan 00:00 → 30 Sep 23:45 | 18 Jun → 30 Sep | 31.6 | file ends 30 Sep 2026; data starts 18 Jun; PM2.5 in 32 % of rows |
| Srikakulam · Chinna Bharatham Colony (6458518) | 100398 | 2026 | 15M | 26,208 | 01 Jan 00:00 → 30 Sep 23:45 | 24 Jul → 06 Sep | 9.4 | file ends 30 Sep 2026; data starts 24 Jul; PM2.5 in 9 % of rows |
| Kakinada · Rama Rao Peta (6458519) | 100399 | 2026 | 15M | 26,208 | 01 Jan 00:00 → 30 Sep 23:45 | 24 Jul → 30 Sep | 17.2 | file ends 30 Sep 2026; data starts 24 Jul; PM2.5 in 17 % of rows |

## 2. Format

- **File name:** `Raw_Data_<year>_site_<CPCB site id>_<station>_<city>_appcb_15M.csv`, one file
  per station and calendar year.
- **Columns (25):** `Timestamp` plus `Name (unit)`.
  - Pollutants: PM2.5, PM10, NO, NO2, NOx (ppb), NH3, SO2, CO (mg/m³), Ozone, Benzene,
    Toluene, Xylene, O Xylene, Eth-Benzene, MP-Xylene; all in µg/m³ unless marked.
  - Weather: AT (°C), RH (%), WS (m/s), WD (deg), RF (mm), TOT-RF (mm), SR (W/mt2),
    BP (mmHg), VWS (m/s).
  - The unit strings use the same characters as OpenAQ's (`µ` U+00B5, `³` U+00B3).
- **Timestamp:** `YYYY-MM-DD HH:MM:SS`, **IST** (no zone written), every 15 min, no
  duplicates. A year file runs from 01 Jan 00:00 to 31 Dec 23:45.
- **The timestamp marks the START of the 15 minutes** (settled 10 Oct 2026, evening).
  - **Evidence:** CPCB's 1-hour file for Amaravati 2023 (`data/raw/cpcb_check/`). Its value
    for hh:00 equals the mean of the 15-min readings stamped hh:00, hh:15, hh:30 and hh:45 for
    100 % of 172,852 values (all 22 columns). Grouping hh:15–hh+1:00 (end stamps) matches only
    2–13 % for pollutants. CPCB averages whatever readings exist, even one.
  - **The same stamps are in the OpenAQ archive** (its API calls them `datetimeTo`), so the
    pipeline treats both sources' stamps as starts. Before 10 Oct evening every hour was
    15 min late (hh:15–hh+1:15).
  - CPCB's own clock is stable: the BAM PM monitors change value at the :45 row in every
    month from 2018 to 2026 at all three long-running stations (solar radiation was no help:
    its curves sit −74 to +46 min from solar noon, depending on the station).
- **Missing values:**
  - Written as `NA`, or as empty fields in the CRLF files.
  - 1.06 M of the 2.94 M rows are completely empty: the 15 empty files plus station
    outages.
  - Some columns are never reported at some stations: O-Xylene before 2023, Xylene at most
    new stations, Eth-/MP-Xylene at Visakhapatnam and Tirumala.
  - **TOT-RF repeats RF** wherever RF has a value. In otherwise empty rows it is 0.00, a
    fill value, so the loader drops it.
- **Values:**
  - PM comes from BAM monitors as whole numbers that change once an hour (at the :45 row),
    so each value repeats four times per hour. Gases and weather change every 15 min.
  - NH3 is measured at all 18 stations, benzene and toluene too.
- **Faults seen:**
  - **1 Jan – 15 May 2026: every value is cut to a whole number** (all stations, all
    columns; 23.7 → 23, 25.8 → 25). OpenAQ has the full values for the same readings. CO in
    mg/m³ becomes useless: 93.5 % of the CPCB CO values in that window are exactly 0, so
    the stuck rule flags 25–76 % of each station's 2026 CO hours.
  - **Amaravati PM10 stuck at 79 µg/m³, 1–5 Jan 2023:** runs of 8–12 hours, plus single
    days later in the year (54 days with 79). It is caught by the stuck rule (101 stuck
    PM10 hours in Jan–Mar 2023).
  - **Frozen values at some 2024–26 station-years** (share of hours flagged stuck):
    - HB Colony and Rajiv Nagar 2026, NO2 72 %;
    - Kanuru 2024, O3 55 %;
    - Anantapur 2026, SO2 46 %;
    - Kadapa 2026, SO2 56 %.

    OpenAQ has exactly the same values where both have data (e.g. HB Colony on 15 Sep 2026:
    PM2.5 27.23 and NO2 12.55 all night, in both). So this is the stations' problem, not the
    export's. The stuck rule handles it.
  - **The two suspect episodes in `docs/data_pipeline.md` are in CPCB too:**
    - Visakhapatnam PM10, 12–16 Sep 2025: the same erratic values, up to 875 µg/m³.
    - Tirupati Vaikuntapuram, 1–2 Jan 2026: PM2.5 up to 989 and PM10 up to 999 µg/m³ while
      NO2 stays at 29 and CO at 0 (truncated).

    The 999 looks like the top of the monitor's range. Both stay flagged; they are faults in
    the source data, not in OpenAQ.
  - **Pressure (BP) labelled mmHg but in hPa** for whole station-years: Srikakulam 2026
    (median 1,002), Anantapur 2022 (925). It is also partly so at Chittoor and Vaikuntapuram
    2022, Kadapa 2023 and Rajiv Nagar 2026. The range check (500–800 mmHg) drops those
    readings (2.9 % of pressure hours).
  - **Rainfall looks like a running total** at Kurnool, Kakinada and Srikakulam 2026: values
    stay high for days, up to 3,220 mm "per 15 min" at Kakinada, and Srikakulam is stuck at
    107.2. Don't use RF from those three without a fix.
  - **A few negative values:** vertical wind speed (normal: up/down), 329 toluene, 223
    rainfall, 1 NH3. The range check drops them.

## 3. Loader (`pipeline/cpcb_manual.py`)

- **Reading:** reads every file in the folder (read only) and writes
  `data/processed/cpcb/inventory.csv`.
- **Raw readings:** turns each 15-min cell into one raw reading in the OpenAQ archive's
  format, written to `readings.parquet` (37.1 M readings):
  - station ID: the OpenAQ location ID via `SITES`. A site OpenAQ doesn't have would get
    900,000,000 + its site ID;
  - sensor ID: −(site × 100 + column), so it never clashes with an OpenAQ ID;
  - parameter, with OpenAQ names where OpenAQ has the parameter;
  - **unit from the header** and the value as written;
  - reading time in UTC (IST − 5:30).
- **Kept as well:** weather, NH3 and benzene/toluene/xylenes (`nh3`, `benzene`, `toluene`,
  `xylene`, `o_xylene`, `ethylbenzene`, `mp_xylene`, `rainfall`, `solar_radiation`,
  `pressure`, `vertical_wind_speed`).
- **Cleaning:** the same code as the OpenAQ history (`clean_openaq.prepare_readings`,
  `hourly_means`, `add_flags`). Output: `hourly.parquet`, 9.7 M rows with the same columns
  as `data/processed/hourly.parquet`. Two additions to the cleaning:
  - unit rules and plausible ranges for the CPCB labels (e.g. `co` in `mg/m³`, `temperature`
    in `°C`, the new parameters). They don't change the OpenAQ output: re-cleaning gives the
    same flags and values to 2·10⁻¹³;
  - suspect periods can name a source. The first OpenAQ month (CO 50× too high) is
    `source="openaq"`, because CPCB's own March 2018 CO is normal (~0.6 mg/m³). Station
    faults (`source=None`) apply to both sources.
- **NOx** is valid since the merge, in ppb: unit rules can differ by source
  (`SOURCE_UNIT_RULES`), so CPCB's "ppb" is taken as labelled and OpenAQ's "ppb" (really
  ppm) is multiplied by 1000.

## 4. Cross-check with OpenAQ (`pipeline/cpcb_compare.py`)

The 15-min readings are joined on station, parameter and timestamp. For each reading in both
sources, the check asks:
- is it the same value (within 0.01, or 0.1 % for large values)?
- if not, does OpenAQ equal CPCB's reading 15 min earlier (OpenAQ late)?
- or is CPCB OpenAQ cut to a whole number (truncated)?

Full table per station, parameter and OpenAQ unit label: `data/reports/cpcb_vs_openaq.csv`.

**Units and agreement by parameter** (readings in both sources; % of them):

| Parameter | OpenAQ label | Readings in both | Same | OpenAQ 15 min late | CPCB truncated | Other | OpenAQ ÷ CPCB |
|---|---|---|---|---|---|---|---|
| PM2.5 | µg/m³ | 598,009 | 84.8 | 5.3 | 9.8 | 0.1 | 1 |
| PM10 | µg/m³ | 611,771 | 85.0 | 5.4 | 9.5 | 0.1 | 1 |
| NO2 | µg/m³ (2018–22) | 113,580 | 94.9 | 4.5 | 0 | 0.5 | 1 |
| NO2 | "ppb" (2025–26) | 477,825 | 70.5 | 11.0 | 18.5 | 0 | **1** → the values are µg/m³ |
| SO2 | µg/m³ (2018–22) | 107,416 | 95.3 | 4.0 | 0 | 0.6 | 1 |
| SO2 | "ppb" | 470,419 | 69.5 | 11.8 | 18.7 | 0 | **1** → µg/m³ |
| NO | "ppb" | 497,940 | 70.7 | 10.2 | 19.0 | 0 | **1** → µg/m³ |
| CO | µg/m³ (2018–22) | 111,767 | 96.2 | 3.3 | 0 | 0.5 | **1000** → label right, ÷1000 for mg/m³ |
| CO | "ppb" | 469,844 | 72.5 | 8.1 | 19.5 | 0 | **1** → mg/m³ |
| O3 | µg/m³ | 581,528 | 76.4 | 8.7 | 14.8 | 0.1 | 1 |
| NOx | "ppb" (after ×1000) | 314,875 | 51.9 | 16.8 | 31.3 | 0 | **0.001** raw → OpenAQ = CPCB ppb ÷ 1000 |
| Temperature, RH, wind | as labelled | 307,544–488,392 | 51–77 | 12–22 | 11–31 | 0 | 1 |

All parameters except NOx: 5.63 M readings in both, 74.7 % same, 10.1 % OpenAQ late,
15.1 % CPCB truncated, **0.07 % other**. OpenAQ's NOx exists only in 2025–26, so more of it
falls in the late and truncated windows.

**NOx:** CPCB's NOx equals NO + NO2 converted to ppb (median ratio 0.99–1.09 at every
station, 1.000 at most), so its "ppb" label is right. OpenAQ's NOx is CPCB's ÷ 1000.
That is ppm with a "ppb" label, which is why it looked impossible (0.01–0.3 next to NO2
≈ 20).

**When the sources disagree** (`data/reports/cpcb_vs_openaq_periods.csv`). Days are
classified from the gases and temperature, which change every 15 min; BAM PM looks equal
under a 15-min shift.

| Days (IST) | Agreement | Which source is right |
|---|---|---|
| 9 Mar – 9 Apr 2018 | mixed (0.3 % same) | CPCB. OpenAQ's first, hourly-only month: CO about 50× too high (32,000 "µg/m³" against CPCB's 0.63 mg/m³) and other values off |
| 16 Apr 2018 – 6 Feb 2022 | same (100 %) | both, except 3–6 Oct 2018 (77 % same) |
| 26 Mar – 31 Oct 2022 | **OpenAQ 15 min late** | CPCB. Its BAM PM still changes at :45, OpenAQ's moves to :00 |
| 19 Feb – 31 Dec 2025 | same (100 %) | both |
| 1 Jan – 15 May 2026 | **CPCB truncated** | OpenAQ (full precision, timestamps aligned) |
| 16 May – 23 Jun 2026 | same (99.9 %) | both |
| 25 Jun – 27 Aug 2026 | **OpenAQ 15 min late** | CPCB, as in 2022 |
| 29 Aug – 30 Sep 2026 | same (100 %) | both |

Consequences (handled by the merge, section 6):
- In the two late periods OpenAQ's readings sit one slot late, so OpenAQ-only hourly means
  there would cover hh:15–hh+1:15 instead of hh:00–hh+1:00. The merge moves them back.
  OpenAQ is aligned again from 29 Aug 2026 (checked to 30 Sep).
- The unit rules in `clean_openaq.py` are confirmed reading by reading; see
  `docs/data_pipeline.md`.

## 5. What CPCB adds (coverage)

Share of each year's hours with a valid PM2.5 value: **OpenAQ only → OpenAQ + CPCB**, after
the same cleaning (`data/reports/cpcb_coverage.csv`; 2026 counts up to 30 Sep). One number
means no change.

| Station | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Amaravati · Secretariat | – | 0 → **10** | 22 → **83** | 36 → **81** | 56 → **95** | 29 → **97** | 22 → **95** | 0 → **90** | 0 → **94** | 78 → **96** | 73 → **94** |
| Rajamahendravaram · Anam Kala Kendram | – | 0 → **29** | 29 → **93** | 50 → **98** | 55 → **93** | 30 → **96** | 25 → **96** | 0 → **91** | 0 → **94** | 80 → **98** | 83 → **94** |
| Visakhapatnam · GVM Corporation | 0 → **39** | 0 → **39** | 27 → **83** | 41 → **86** | 61 → **91** | 32 → **94** | 27 → **95** | 0 → **91** | 0 → **95** | 78 → **97** | 86 → **97** |
| Tirupati · Tirumala | 0 → **46** | – | 24 | 50 | 66 | 32 | 27 | – | – | 81 → **97** | 88 → **98** |
| Vijayawada · PWD Grounds | – | – | 20 | 27 | 0 | – | – | – | – | – | – |
| Anantapur · Gulzarpet | – | – | – | – | – | – | 4 → **35** | 0 → **88** | 0 → **79** | 73 → **88** | 79 → **90** |
| Chittoor · Gangineni Cheruvu | – | – | – | – | – | – | 0 → **7** | 0 → **97** | 0 → **77** | 51 → **88** | 72 → **88** |
| Tirupati · Vaikuntapuram | – | – | – | – | – | – | 0 → **13** | 0 → **75** | 0 → **66** | 64 → **77** | 78 → **90** |
| Vijayawada · Kanuru | – | – | – | – | – | – | – | 0 → **61** | 0 → **68** | 31 → **47** | 51 → **67** |
| Kadapa · Yerramukkapalli | – | – | – | – | – | – | – | 0 → **77** | 0 → **75** | 68 → **86** | 76 → **89** |
| Vijayawada · HB Colony | – | – | – | – | – | – | – | 0 → **31** | 0 → **89** | 73 → **94** | 66 → **84** |
| Vijayawada · Rajiv Gandhi Park | – | – | – | – | – | – | – | 0 → **33** | 0 → **94** | 69 → **95** | 54 → **83** |
| Vijayawada · Rajiv Nagar | – | – | – | – | – | – | – | – | 0 → **69** | 48 → **66** | 72 → **91** |
| Guntur · Rajendra Nagar North | – | – | – | – | – | – | – | – | – | – | 53 → **73** |
| Machilipatnam · Srinivas Nagar Colony | – | – | – | – | – | – | – | – | – | – | 40 → **56** |
| Eluru · District Court | – | – | – | – | – | – | – | – | – | – | 66 → **74** |
| Nellore · Ambedkar Nagar | – | – | – | – | – | – | – | – | – | – | 57 |
| Kurnool · Sita Rama Nagar | – | – | – | – | – | – | – | – | – | – | 29 → **34** |
| Srikakulam · Chinna Bharatham Colony | – | – | – | – | – | – | – | – | – | – | 9 → **10** |
| Kakinada · Rama Rao Peta | – | – | – | – | – | – | – | – | – | – | 18 → **20** |

**Totals** (from the coverage check, each source cleaned on its own):
- Valid PM2.5 station-hours: OpenAQ 214,230; CPCB 455,212; in both 183,498.
- **CPCB adds 271,714**, of which 235,412 are before 2025.
- OpenAQ adds 30,732 that CPCB lacks: Tirumala 2018–22 (no CPCB files), PWD Grounds,
  Nellore, and gaps in the CPCB files.
- Combined: 485,944, 2.3 times the OpenAQ archive. The merged main table (11 Oct) has
  486,152, after the merge rules and the station faults found since (Kanuru, HB Colony,
  Rajiv Nagar).

**The Nov 2022 – Jan 2025 gap** (no OpenAQ data at all), valid PM2.5 hours from CPCB:

| Station | Hours | Share of the 27 months | From |
|---|---|---|---|
| Visakhapatnam · GVM Corporation | 18,484 | 94 % | 1 Nov 2022 |
| Rajamahendravaram · Anam Kala Kendram | 18,418 | 93 % | 1 Nov 2022 |
| Amaravati · Secretariat | 18,354 | 93 % | 1 Nov 2022 |
| Anantapur · Gulzarpet | 16,646 | 85 % | 1 Nov 2022 |
| Chittoor · Gangineni Cheruvu | 16,043 | 81 % | 21 Nov 2022 |
| Kadapa · Yerramukkapalli | 13,998 | 71 % | 24 Jan 2023 |
| Tirupati · Vaikuntapuram | 13,821 | 70 % | 15 Nov 2022 |
| Vijayawada · Kanuru | 11,926 | 61 % | 10 Feb 2023 |
| Vijayawada · Rajiv Gandhi Park | 11,793 | 60 % | 31 Aug 2023 |
| Vijayawada · HB Colony | 11,111 | 56 % | 1 Sep 2023 |
| Vijayawada · Rajiv Nagar | 6,823 | 35 % | 31 Jan 2024 |
| Tirupati · Tirumala | 647 | 3 % | Jan 2025 only (no 2017–24 files) |

What this changes:
- **History:** the long-running stations become continuous from 2018 (2016 for
  Visakhapatnam), which is enough history for the forecasting models. Eight more stations
  (Anantapur, Chittoor, Vaikuntapuram, Kadapa and four in Vijayawada) go
  back to 2022–24 instead of Feb 2025.
- The 2026 stations start about when OpenAQ shows (Guntur, Machilipatnam, Eluru 11 Mar 2026;
  Srikakulam and Kakinada 24 Jul; Kurnool 18 Jun, OpenAQ 30 Jun).
- More stations per day (up to 11 in 2023–24), so the daily map covers 2023–24 too.

## 6. Merge rule (approved and applied 10 Oct 2026; site 5666 added 11 Oct)

`pipeline/clean_history.py` merges the **15-min readings**, before the hourly means, and
runs the cleaning once on the union. Every reading carries `source` (`cpcb` / `openaq`);
every hour carries `cpcb`, `openaq` or `mixed`.

1. **CPCB wins where both have a reading.** It is the source OpenAQ copies, its timestamps
   stay consistent from 2018 to 2026 (the BAM check), and it has no ingestion problems,
   unlike OpenAQ (wrong first month in 2018; 15 min late in 2022 and Jun–Aug 2026).
2. **1 Jan – 15 May 2026 (IST): OpenAQ wins** where it has the reading. In that window
   CPCB's export cut every value to a whole number, while OpenAQ's values are full precision
   and aligned in time.
   - **Damage check.** For CPCB-only readings in the window, the low bias of cutting to a
     whole number was measured on full-precision values (OpenAQ's in the window, or CPCB's
     own 2025 values for what OpenAQ lacks). The parameters split cleanly, with nothing
     between 5 % and 30 %:

     | Parameter | Mean level | Low bias | Use |
     |---|---|---|---|
     | CO | 0.57 mg/m³ | 89 % (94 % become 0) | **invalid** |
     | Benzene, toluene, xylenes (all six) | 0.3–1.4 µg/m³ | 37–88 % | **invalid** |
     | Wind speed | 1.0 m/s | 38 % | **invalid** |
     | Vertical wind speed | 1.0 m/s | 47 % | **invalid** |
     | Rain | 0.03 mm per 15 min | 55 % | **invalid** |
     | NO | 9.8 µg/m³ | 4.8 % | kept |
     | SO2 | 12.2 µg/m³ | 3.9 % | kept |
     | NH3 | 15.9 µg/m³ | 2.8 % | kept |
     | NOx | about 19 ppb | about 2.5 % | kept |
     | NO2 | 22.1 µg/m³ | 2.2 % | kept |
     | Temperature | 28.9 °C | 1.7 % (−0.5 °C) | kept |
     | O3 | 28.5 µg/m³ | 1.6 % | kept |
     | PM2.5, PM10 | 42, 79 µg/m³ | < 1 % (BAM values are whole numbers anyway) | kept |
     | RH, wind direction, radiation, pressure | | < 0.5 % | kept |

   - **Implementation:** the damaged parameters are a `SuspectPeriod` with
     `source="cpcb"` (`TRUNCATION_DAMAGED`).
3. **OpenAQ's two late periods are moved back 15 min** before merging: stamps from
   26 Mar to 31 Oct 2022 (all OpenAQ data of 2022 after 6 Feb), and from 23 Jun 2026 16:45
   to 27 Aug 2026 08:00 IST (the edges found reading by reading). CPCB replaces most of these
   readings; the move keeps OpenAQ-only stations right (Nellore) and avoids counting a
   reading twice, 15 min apart.
4. **A source's known problem only flags hours made of that source's readings.** Where the
   other source covers the same hour, the problem readings are dropped instead.
   - **OpenAQ:** its first month (Mar–Apr 2018, CO 50× too high).
   - **CPCB:** the damaged parameters above.
5. **OpenAQ-only data is kept:**
   - Tirumala 2018–22 and PWD Grounds 2018–20 (no CPCB files);
   - Nellore;
   - everything after 30 Sep 2026, and the live feed.
6. **NOx is valid**, in ppb (CPCB as labelled, OpenAQ ×1000). **NH3 stays out of the AQI**
   (`docs/aqi_method.md`).
7. **CPCB site 5666 is Vaikuntapuram from its start** (15 Nov 2022), decided 11 Oct 2026
   (section 7). `HELD_BACK` can still leave a site's early data out; it is empty.

**What the rules did** (`data/processed/merge_report.csv`, per station):

| | Readings (11 Oct) |
|---|---|
| Merged readings | 37,763,659 |
| CPCB only | 31,088,975 (10 Oct, without site 5666's 2022–24: 29,860,308) |
| OpenAQ only | 742,831 |
| In both, CPCB kept | 4,793,503 |
| In both, OpenAQ kept (2026 window) | 1,169,267 |
| OpenAQ moved back 15 min | 113,915 (58,396 of them at Nellore) |
| Problem readings dropped (other source covered the hour) | 30,917 |
| Problem readings kept, their hours flagged | 1,093,452 |
| Held back | 0 (10 Oct: 1,228,667, site 5666 before 2025) |

Hours by source: CPCB 9,340,863, OpenAQ 495,642, mixed 109,329.

## 7. Site 5666 before 2025: Vaikuntapuram, not the old Tirumala station

**Question:** the portal has no Tirumala files (site 258) for 2017–2024. CPCB site 5666
"Vaikuntapuram, Tirupati" has data from Nov 2022, while OpenAQ has Vaikuntapuram only from
2025. Is 5666's 2022–24 data really the old Tirumala station?

**No overlap to compare value by value.**
- OpenAQ's Tirumala (5649) data ends on 31 Oct 2022, when OpenAQ's statewide gap starts.
- Site 5666's 2017 and 2018 files are empty, and its data starts on 15 Nov 2022.
- Site 258 has no 2017–24 files.

So the comparison uses fingerprints (`data/reports/cpcb_site5666_check.csv`, from
`pipeline.cpcb_compare`). Tirumala is a hill site at about 900 m; Vaikuntapuram is in
Tirupati town, about 9 km away.

| Fingerprint | Site 5666, Nov 2022 – 2024 | Site 5666, 2025–26 (Vaikuntapuram) | Tirumala (OpenAQ 2018–22, CPCB 258) | Points to |
|---|---|---|---|---|
| Pressure, monthly medians | 712–739 mmHg (yearly 722) | 712–735 (yearly 720) | not reported; at 900 m about 680 expected | Vaikuntapuram |
| Temperature vs Chittoor (plain, 30 km) | within ±1.5 °C in 2023 | within ±1.6 °C | Tirumala runs 4–7 °C cooler than Vaikuntapuram | Vaikuntapuram |
| Wind speed, monthly medians | 0.2–0.3 m/s | 0.0–0.2 | 0.2–1.2 | Vaikuntapuram |
| PM2.5 daily cycle (relative to the daily mean) | dip at 09–12 h (0.78), peak at 21 h (1.39) | dip 0.81, peak 1.22 | no midday dip (0.93–0.97), peak 1.13 | Vaikuntapuram |
| PM2.5 monsoon median | 25 µg/m³ | 33 | 13–14 | Vaikuntapuram |
| SO2 medians | 4.0–5.7 | 9.5–13 | 3.8–5.8 | Tirumala (weak: analyser levels differ) |
| Start date | 15 Nov 2022 | | | Same batch as Chittoor (21 Nov 2022), Kanuru and Kadapa (Jan 2023) |

**Verdict:** site 5666's 2022–24 data is Vaikuntapuram, not Tirumala.
- The altitude signs are unambiguous: pressure is the same before and after 2025, and
  temperature tracks the plain.
- Wind, the daily cycle and the monsoon level are all those of the town.

**Decision (11 Oct 2026): merged into Vaikuntapuram (3409373)** from 15 Nov 2022, as the
loader maps it by default (`HELD_BACK` emptied). That added 13,467 valid PM2.5 hours
(Nov 2022 – Dec 2024).
- Tirumala has no data for 2023–24 anywhere; that is a real gap.
- From Jun to Dec 2024 the site's temperature reads 6–7 °C below Chittoor, a sensor problem
  (`docs/weather_qa.md`; weather is not used).
- The site's solar radiation has a night-time offset on nearly every day, and its rain
  channel is a counter; both are marked invalid by the weather rules.
- **What it changes:** Vaikuntapuram now has winters 2022–25 and monsoons 2023–26, and
  Tirupati has a station on the map for 2023–24.
