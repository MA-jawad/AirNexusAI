"""Tests for pipeline/cpcb_manual.py on small made-up CPCB portal files.

Run: .venv/bin/python -m pytest tests/test_cpcb_manual.py
"""

import pandas as pd

from pipeline import clean_openaq as co
from pipeline import cpcb_manual as cm

HEADER = ["Timestamp", "PM2.5 (µg/m³)", "NO2 (µg/m³)", "NOx (ppb)", "CO (mg/m³)",
          "NH3 (µg/m³)", "AT (°C)", "RF (mm)", "TOT-RF (mm)"]  # fmt: skip


def write_file(root, name, rows, crlf=False):
    """A CPCB raw-data file. rows: lists of strings, one per column of HEADER."""
    path = root / name
    end = "\r\n" if crlf else "\n"
    lines = [",".join(HEADER)] + [",".join(r) for r in rows]
    path.write_bytes((end.join(lines) + end).encode("utf-8"))
    return path


def readings(path):
    con = cm.load_raw([path])
    return con.sql("SELECT * FROM raw ORDER BY parameter, reading_utc").df()


def test_parse_name_and_header():
    f = cm.parse_name(
        cm.Path("Raw_Data_2023_site_1406_secretariat_amaravati_appcb_15M.csv")
    )
    assert (f.year, f.site_id, f.name, f.frequency, f.is_copy) == (
        2023, 1406, "secretariat_amaravati_appcb", "15M", False,
    )  # fmt: skip
    copy = cm.parse_name(cm.Path("Raw_Data_2023_site_1406_x_appcb_15M (1).csv"))
    assert copy.is_copy and copy.frequency == "15M"
    assert cm.parse_name(cm.Path("stations.csv")) is None

    cols = cm.parse_header(HEADER)
    assert cols[0] == cm.Column("PM2.5 (µg/m³)", "PM2.5", "µg/m³", 1)
    assert cols[3].unit == "mg/m³"
    assert cm.parse_header(["date", "pm25"]) is None


def test_load_raw_units_times_and_missing_values(tmp_path):
    path = write_file(
        tmp_path,
        "Raw_Data_2023_site_1406_secretariat_amaravati_appcb_15M.csv",
        [
            ["2023-01-01 00:00:00", "43.00", "11.30", "7.60", "0.64", "15.7", "22.2", "0.00", "0.00"],
            ["2023-01-01 00:15:00", "NA", "", "NA", "NA", "NA", "NA", "NA", "0.00"],
        ],
        crlf=True,
    )  # fmt: skip
    r = readings(path)
    # Only real values: "NA" and empty fields are skipped, TOT-RF is dropped.
    assert sorted(r["parameter"]) == [
        "co",
        "nh3",
        "no2",
        "nox",
        "pm25",
        "rainfall",
        "temperature",
    ]
    assert (r["location_id"] == 5408).all() and (r["cpcb_site_id"] == 1406).all()
    # IST timestamp -> UTC; the timestamp is kept as the reading's end, as in the OpenAQ archive.
    assert (r["reading_utc"] == pd.Timestamp("2022-12-31 18:30")).all()
    units = dict(zip(r["parameter"], r["raw_unit"]))
    assert (
        units["co"] == "mg/m³"
        and units["nox"] == "ppb"
        and units["temperature"] == "°C"
    )
    assert r.set_index("parameter").loc["co", "raw_value"] == 0.64
    assert r.set_index("parameter").loc["pm25", "sensor_id"] == -(1406 * 100 + 1)


def test_unknown_site_gets_a_new_station_id(tmp_path):
    path = write_file(
        tmp_path,
        "Raw_Data_2026_site_7777_harbour_park_visakhapatnam_appcb_15M.csv",
        [["2026-09-01 10:00:00", "20", "NA", "NA", "NA", "NA", "NA", "NA", "0.00"]],
    )
    assert readings(path)["location_id"].tolist() == [cm.NEW_STATION_BASE + 7777]


def test_inventory_flags_empty_partial_and_copies(tmp_path):
    full = [["2023-01-01 00:00:00", "40", "10", "5", "0.5", "NA", "25", "0", "0"],
            ["2023-12-31 23:45:00", "NA", "NA", "NA", "NA", "NA", "NA", "NA", "0.00"]]  # fmt: skip
    empty = [["2018-01-01 00:00:00"] + ["NA"] * 7 + ["0.00"],
             ["2018-12-31 23:45:00"] + ["NA"] * 7 + ["0.00"]]  # fmt: skip
    partial = [["2026-01-01 00:00:00", "40", "10", "5", "0.5", "NA", "25", "0", "0"],
               ["2026-09-30 23:45:00", "41", "10", "5", "0.5", "NA", "25", "0", "0"]]  # fmt: skip
    files = [
        write_file(tmp_path, "Raw_Data_2023_site_1406_a_appcb_15M.csv", full),
        write_file(tmp_path, "Raw_Data_2023_site_1406_a_appcb_15M (1).csv", full),
        write_file(tmp_path, "Raw_Data_2018_site_5632_b_appcb_15M.csv", empty),
        write_file(tmp_path, "Raw_Data_2026_site_260_c_appcb_15M.csv", partial),
    ]
    (tmp_path / "notes.csv").write_text("a,b\n1,2\n")
    files.append(tmp_path / "notes.csv")
    inv = cm.inventory(files).set_index("file")
    notes = inv["notes"].to_dict()

    assert "browser copy" in notes["Raw_Data_2023_site_1406_a_appcb_15M (1).csv"]
    assert (
        "same data as Raw_Data_2023_site_1406_a_appcb_15M (1).csv"
        in notes["Raw_Data_2023_site_1406_a_appcb_15M.csv"]
    )
    assert notes["Raw_Data_2018_site_5632_b_appcb_15M.csv"] == "empty: every value NA"
    assert "file ends 30 Sep 2026" in notes["Raw_Data_2026_site_260_c_appcb_15M.csv"]
    assert "not a CPCB" in notes["notes.csv"]
    assert inv.loc["Raw_Data_2023_site_1406_a_appcb_15M.csv", "pct_pm25"] == 50.0

    # The copy is skipped when its original is there; empty and non-CPCB files too.
    loaded = [p.name for p in cm.files_to_load(inv.reset_index(), files)]
    assert loaded == [
        "Raw_Data_2023_site_1406_a_appcb_15M.csv",
        "Raw_Data_2026_site_260_c_appcb_15M.csv",
    ]


def test_same_cleaning_but_openaq_feed_problems_skipped(tmp_path):
    # March 2018: the OpenAQ feed had CO 50x too high, so OpenAQ data is suspect then;
    # CPCB's own files are fine for the same month.
    rows = [
        [f"2018-03-05 {h:02d}:{m:02d}:00", "40", "20", "10", "0.60", "NA", "25", "0", "0"]
        for h in range(2) for m in (0, 15, 30, 45)
    ]  # fmt: skip
    path = write_file(tmp_path, "Raw_Data_2018_site_260_gvm_appcb_15M.csv", rows)
    con = cm.load_raw([path])
    co.prepare_readings(con, source="cpcb")
    hourly = co.hourly_means(con)
    assert (hourly["source"] == "cpcb").all()

    cpcb = co.add_flags(hourly)
    assert (cpcb.loc[cpcb["parameter"] == "co", "flag"] == "ok").all()
    assert (cpcb.loc[cpcb["parameter"] == "co", "unit"] == "mg/m³").all()
    nox = cpcb[cpcb["parameter"] == "nox"]
    assert (
        nox["valid"].all()
        and (nox["unit"] == "ppb").all()
        and nox["value"].iat[0] == 10
    )

    openaq = co.add_flags(hourly.assign(source="openaq"))
    assert (openaq.loc[openaq["parameter"] == "co", "flag"] == "suspect_period").all()
