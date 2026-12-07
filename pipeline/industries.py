"""Industrial sites in AP for the website's industries layer (v2, 17 Oct 2026).

Steps (docs/industries.md):
1. OSM candidates from the Geofabrik South India extract (data/raw/osm/): power plants,
   wastewater plants, man_made=works / kiln, objects with an industrial=* tag, and
   landuse=industrial / port areas. Nodes give their location, ways and relations the
   area-weighted centroid of their outer rings. Only sites in AP's H3 grid cells are kept.
2. Type: from OSM tags first (plant:source, industrial=*, man_made), then from keywords in
   the name or operator (TYPE_WORDS). Every site records which rule gave its type.
3. Duplicates: the same type and the same name (after dropping "Ltd", "Pvt" ...) within
   MERGE_KM are one site (the largest area is kept, missing fields filled from the others).
4. Power plants: matched to the WRI Global Power Plant Database v1.3.0 (CC BY 4.0;
   data/raw/wri_gppd/) within WRI_KM, same fuel family: capacity when OSM has none,
   commissioning year, fuel when OSM has none.
5. Tier (TIER rules): 1 = major (coal power, large steel / cement / refinery, large
   chemical / fertilizer, large ports), 2 = medium units and industrial estates,
   3 = small units, brick kilns, wastewater. Solar, wind and hydro are "renewable": no tier,
   their own map switch.
6. Satellite NO2: the site's H3 cell's Sentinel-5P tropospheric NO2, mean of the last 365
   days, divided by the mean over all AP cells.
7. Clusters: DBSCAN (haversine, eps CLUSTER_KM, at least CLUSTER_MIN sites) on tier 1-2
   sites of one family (CLUSTER_FAMILIES); an outline (convex hull + OUTLINE_KM) and the
   nearest town for the label.

Every filled field has its source in `sources` (JSON: field -> source).
Output: data/processed/industries.parquet, data/processed/industry_clusters.parquet.
© OpenStreetMap contributors (ODbL); WRI Global Power Plant Database (CC BY 4.0).

Run from the project root (about 2 min; after pipeline.grid_pm25 for the cells):
    .venv/bin/python -m pipeline.industries
"""

import json
import re
from pathlib import Path

import h3
import numpy as np
import pandas as pd

from ml.features import OSM_FILE, _ring_area_km2, haversine_km
from pipeline.clean_openaq import PROCESSED_DIR

ROOT = Path(__file__).resolve().parent.parent
OUT = PROCESSED_DIR / "industries.parquet"
OUT_CLUSTERS = PROCESSED_DIR / "industry_clusters.parquet"
WRI_DIR = ROOT / "data" / "raw" / "wri_gppd"
H3_RES = 6
MIN_UNNAMED_AREA_KM2 = (
    0.2  # unnamed, untyped industrial areas smaller than this: dropped
)
MIN_NAMED_AREA_KM2 = (
    0.05  # named but untyped industrial areas smaller than this: dropped
)
MERGE_KM = 2.0
WRI_KM = 5.0
CLUSTER_KM = 15.0
CLUSTER_MIN = 3
OUTLINE_KM = 2.0
NO2_DAYS = 365

TYPES = [
    "coal_power", "gas_power", "other_power", "steel", "cement", "refinery", "fertilizer",
    "chemical_pharma", "metal_alloy", "port", "brick_kiln", "industrial_estate",
    "wastewater", "other_industry", "solar", "wind", "hydro",
]  # fmt: skip
RENEWABLE = {"solar", "wind", "hydro"}
CLUSTER_FAMILIES = {
    "coal_power": "coal_power",
    "gas_power": "gas_power",
    "steel": "steel_metal",
    "metal_alloy": "steel_metal",
    "cement": "cement",
    "chemical_pharma": "chemical",
    "fertilizer": "chemical",
    "refinery": "chemical",
    "port": "port",
}

POWER_SOURCE = {
    "coal": "coal_power", "lignite": "coal_power", "gas": "gas_power", "oil": "gas_power",
    "diesel": "gas_power", "solar": "solar", "wind": "wind", "hydro": "hydro",
    "biomass": "other_power", "biofuel": "other_power", "biogas": "other_power",
    "waste": "other_power", "nuclear": "other_power",
}  # fmt: skip
INDUSTRIAL_TAG = {
    "steelmaking": "steel", "steel": "steel", "iron": "steel", "cement": "cement",
    "refinery": "refinery", "petrochemical": "refinery", "chemical": "chemical_pharma",
    "chemicals": "chemical_pharma", "pharmaceutical": "chemical_pharma",
    "fertilizer": "fertilizer", "port": "port", "container_terminal": "port",
    "brickyard": "brick_kiln", "brickworks": "brick_kiln", "factory": "other_industry",
    "grinding_mill": "other_industry", "rice_mill": "other_industry",
    "sawmill": "other_industry", "food_industry": "other_industry",
    "mine": None, "depot": None, "warehouse": None, "scrap_yard": None,
    "slaughterhouse": None, "pump_house": None, "wellsite": None, "storage": None,
    "distributor": None, "cooling": None, "oil": None, "natural_gas": None,
}  # fmt: skip
# Name / operator keywords, first match wins (case-insensitive).
TYPE_WORDS = [
    ("port", r"\b(port|harbour|harbor|jetty)\b|container terminal|coal terminal"),
    ("refinery", r"refiner|petrochem"),
    ("fertilizer", r"fertili[sz]er|\burea\b|coromandel"),
    ("cement", r"cement"),
    ("steel", r"\bsteel|ispat|sponge|\bspong\b|\btmt\b|rolling mill"),
    ("metal_alloy", r"ferro|alloy|alumin|smelter|\bzinc\b|rare earth|\bmetals?\b|hindalco|foundry"),
    ("brick_kiln", r"\bbricks?\b|\bkiln"),
    ("chemical_pharma", (r"pharma|\bdrugs?\b|laborator|\blabs?\b|chemi|\bchem\b|bio ?tech|"
                         r"life ?science|\bpaints?\b|aromatic|carbon|"
                         r"dr\.? ?reddy|hetero|aurobindo|divi'?s|laurus|natco|granules|mylan")),
    ("industrial_estate", (r"industrial (estate|park|area|development area|corridor|cluster|hub)|"
                           r"\bida\b|\bsez\b|apiic|auto ?nagar|msme park|textile park|apparel|"
                           r"logistics park|food park")),
    ("other_industry", (r"indian oil|bharat petrol|hindustan petrol|\b(hpcl|bpcl|iocl?|gail|lpg|pol|ongc)\b|"
                        r"oil terminal|petroleum|sugar|mill|industr|factory|works|ltd|limited")),
]  # fmt: skip
NOT_INDUSTRY = r"godown|warehouse|depot|\byard\b|shed|cold storage|\bbus\b|apsrtc|railway|loco|tank|water|petrol bunk|substation"
LEGAL = r"\b(ltd|limited|pvt|private|india|co|company|the|plant|unit|corporation|corp|inc)\b"


# ---------------------------------------------------------------------------- extract


def wanted(t: dict) -> bool:
    return (
        t.get("power") == "plant"
        or t.get("man_made") in ("power_plant", "wastewater_plant", "works", "kiln")
        or t.get("amenity") == "power_station"
        or t.get("landuse") in ("industrial", "port")
        or "industrial" in t
    )


def extract(path: Path = OSM_FILE) -> pd.DataFrame:
    import osmium

    keys = ("power", "man_made", "amenity", "landuse", "industrial")
    fp = (
        osmium.FileProcessor(str(path))
        .with_locations()
        .with_areas(osmium.filter.KeyFilter(*keys))
        .with_filter(osmium.filter.KeyFilter(*keys))
    )
    rows = []
    for obj in fp:
        tags = dict(obj.tags)
        if not wanted(tags):
            continue
        if obj.is_node():
            if not obj.location.valid() or tags.get("landuse"):
                continue
            rows.append((f"n{obj.id}", obj.location.lat, obj.location.lon, 0.0, tags))
        elif obj.is_area():
            total, clat, clon = 0.0, 0.0, 0.0
            for outer in obj.outer_rings():
                ring = [(n.lon, n.lat) for n in outer]
                if len(ring) < 4:
                    continue
                area, la, lo = _ring_area_km2(ring)
                total, clat, clon = total + area, clat + la * area, clon + lo * area
            if total > 0:
                osm_id = ("w" if obj.from_way() else "r") + str(obj.orig_id())
                rows.append((osm_id, clat / total, clon / total, total, tags))
    d = pd.DataFrame(rows, columns=["osm_id", "lat", "lon", "area_km2", "tags"])
    return d.drop_duplicates("osm_id").reset_index(drop=True)


def in_ap(sites: pd.DataFrame, cells: pd.DataFrame) -> pd.DataFrame:
    index = {c: i for i, c in enumerate(cells.sort_values("cell")["h3"])}
    cell = [
        index.get(h3.latlng_to_cell(la, lo, H3_RES))
        for la, lo in zip(sites["lat"], sites["lon"])
    ]
    out = sites.assign(cell=cell)
    return out[out["cell"].notna()].astype({"cell": "int32"}).reset_index(drop=True)


# ---------------------------------------------------------------------------- classify


def capacity_mw(text: str | None) -> float | None:
    """'1650 MW', '1.5 GW', '500 kW' -> MW; 'yes' or nothing -> None."""
    m = re.match(r"\s*([\d.]+)\s*(gw|mw|kw|w)?\s*$", str(text or ""), re.IGNORECASE)
    if not m:
        return None
    unit = (m.group(2) or "mw").lower()
    return float(m.group(1)) * {"gw": 1000, "mw": 1, "kw": 1e-3, "w": 1e-6}[unit]


def name_type(text: str) -> tuple[str | None, str | None]:
    for typ, pattern in TYPE_WORDS:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            return typ, m.group(0).strip()
    return None, None


def classify(tags: dict, area_km2: float) -> tuple[str | None, str]:
    """(type, the rule that gave it); type None = not an industrial source we show."""
    name = tags.get("name") or tags.get("name:en") or ""
    words = f"{name} {tags.get('operator', '')}".strip()
    if (
        tags.get("power") == "plant"
        or tags.get("man_made") == "power_plant"
        or tags.get("amenity") == "power_station"
    ):
        src = (
            (tags.get("plant:source") or tags.get("generator:source") or "")
            .split(";")[0]
            .strip()
        )
        if src in POWER_SOURCE:
            return POWER_SOURCE[src], f"OSM plant:source={src}"
        typ, word = name_type(name)
        if re.search(r"thermal|\bt\.?p\.?p\b|\bs?tps\b", name, re.IGNORECASE):
            return "coal_power", "name contains 'thermal'/TPP (OSM gives no source)"
        if re.search(r"\bgas\b|combined cycle|ccpp|ccgt", name, re.IGNORECASE):
            return (
                "gas_power",
                "name contains 'gas'/combined cycle (OSM gives no source)",
            )
        if re.search(r"solar", name, re.IGNORECASE):
            return "solar", "name contains 'solar'"
        return "other_power", "OSM power=plant without a source"
    if tags.get("man_made") == "wastewater_plant":
        return "wastewater", "OSM man_made=wastewater_plant"
    ind = tags.get("industrial")
    if ind in INDUSTRIAL_TAG and INDUSTRIAL_TAG[ind] not in (None, "other_industry"):
        return INDUSTRIAL_TAG[ind], f"OSM industrial={ind}"
    if tags.get("man_made") == "kiln":
        return "brick_kiln", "OSM man_made=kiln"
    if tags.get("landuse") == "port":
        return "port", "OSM landuse=port"
    if ind in INDUSTRIAL_TAG and INDUSTRIAL_TAG[ind] is None and not name:
        return None, f"OSM industrial={ind} (not an emission source we show)"
    if re.search(NOT_INDUSTRY, words, re.IGNORECASE):
        return None, "name says depot / godown / yard (not shown)"
    typ, word = name_type(words) if words else (None, None)
    if typ and typ != "other_industry":
        return typ, f"name/operator contains '{word}'"
    if ind in INDUSTRIAL_TAG and INDUSTRIAL_TAG[ind] == "other_industry":
        return "other_industry", f"OSM industrial={ind}"
    if tags.get("man_made") == "works":
        return "other_industry", "OSM man_made=works"
    if tags.get("landuse") == "industrial":
        if name and area_km2 >= MIN_NAMED_AREA_KM2:
            return "other_industry", "OSM landuse=industrial, named"
        if not name and area_km2 >= MIN_UNNAMED_AREA_KM2:
            return (
                "industrial_estate",
                f"OSM landuse=industrial, unnamed, >= {MIN_UNNAMED_AREA_KM2} km²",
            )
    return None, "too small or untyped"


def status_of(tags: dict) -> str | None:
    if (
        tags.get("construction")
        or tags.get("power") == "construction"
        or any(k.startswith("construction:") for k in tags)
    ):
        return "construction"
    if tags.get("disused") == "yes" or any(
        k.startswith(("disused:", "abandoned:")) for k in tags
    ):
        return "disused"
    return None


def build_sites(raw: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for r in raw.itertuples():
        t = r.tags
        typ, rule = classify(t, r.area_km2)
        if typ is None:
            continue
        src: dict[str, str] = {"type": rule, "location": "OSM"}
        name = t.get("name") or t.get("name:en") or None
        if name:
            src["name"] = "OSM name"
        operator = t.get("operator") or t.get("owner") or None
        if operator:
            src["operator"] = "OSM operator" if t.get("operator") else "OSM owner"
        cap = capacity_mw(t.get("plant:output:electricity"))
        if cap is not None:
            src["capacity_mw"] = "OSM plant:output:electricity"
        fuel = (t.get("plant:source") or "").split(";")[0].strip() or None
        if fuel:
            src["fuel"] = "OSM plant:source"
        status = status_of(t)
        if status:
            src["status"] = "OSM lifecycle tag"
        product = t.get("product") or None
        if product:
            src["product"] = "OSM product"
        rows.append({"osm_id": r.osm_id, "type": typ, "name": name, "operator": operator,
                     "capacity_mw": cap, "fuel": fuel, "status": status, "product": product,
                     "commissioning_year": None, "lat": r.lat, "lon": r.lon,
                     "area_km2": r.area_km2, "sources": src})  # fmt: skip
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------- merge


def norm_name(name: str | None) -> str:
    s = re.sub(r"[’'`.,&()\-]", " ", name.lower() if isinstance(name, str) else "")
    s = re.sub(LEGAL, " ", s)
    return re.sub(r"\s+", " ", s).strip()


def merge_duplicates(sites: pd.DataFrame) -> pd.DataFrame:
    """Same type + same normalised name within MERGE_KM -> one site (largest area kept)."""
    sites = sites.sort_values("area_km2", ascending=False).reset_index(drop=True)
    keep = np.ones(len(sites), bool)
    key = sites["name"].map(norm_name)
    for i in range(len(sites)):
        if not keep[i] or not key[i]:
            continue
        same = (sites["type"] == sites.at[i, "type"]) & (key == key[i]) & keep
        same.iloc[: i + 1] = False
        if not same.any():
            continue
        j = np.flatnonzero(same)
        d = haversine_km(
            sites.at[i, "lat"],
            sites.at[i, "lon"],
            sites.loc[j, "lat"],
            sites.loc[j, "lon"],
        )
        for k in j[np.asarray(d) <= MERGE_KM]:
            for f in ("operator", "capacity_mw", "fuel", "status", "product"):
                if pd.isna(sites.at[i, f]) and not pd.isna(sites.at[k, f]):
                    sites.at[i, f] = sites.at[k, f]
                    sites.at[i, "sources"] = {
                        **sites.at[i, "sources"],
                        f: sites.at[k, "sources"].get(f, "OSM"),
                    }
            keep[k] = False
    return sites[keep].reset_index(drop=True)


# ---------------------------------------------------------------------------- WRI


def load_wri(wri_dir: Path = WRI_DIR) -> pd.DataFrame:
    files = sorted(wri_dir.glob("*/global_power_plant_database.csv"))
    if not files:
        return pd.DataFrame(columns=["name", "capacity_mw", "primary_fuel", "commissioning_year",
                                     "latitude", "longitude", "gppd_idnr"])  # fmt: skip
    g = pd.read_csv(files[-1], low_memory=False)
    return g[g["country"] == "IND"].reset_index(drop=True)


WRI_FAMILY = {"Coal": "coal_power", "Gas": "gas_power", "Oil": "gas_power",
              "Biomass": "other_power", "Waste": "other_power", "Petcoke": "coal_power"}  # fmt: skip


def match_wri(sites: pd.DataFrame, wri: pd.DataFrame) -> pd.DataFrame:
    """Fill capacity (when OSM has none), fuel and commissioning year from the WRI entry
    within WRI_KM of the same fuel family: the one whose name shares a word, else the
    nearest."""
    power = sites.index[sites["type"].isin(["coal_power", "gas_power", "other_power"])]
    w = wri[wri["primary_fuel"].isin(WRI_FAMILY)].reset_index(drop=True)
    if w.empty:
        return sites
    for i in power:
        s = sites.loc[i]
        fam = w["primary_fuel"].map(WRI_FAMILY)
        ok = (fam == s["type"]) | (s["type"] == "other_power")
        d = np.asarray(haversine_km(s["lat"], s["lon"], w["latitude"], w["longitude"]))
        cand = np.flatnonzero(ok.to_numpy() & (d <= WRI_KM))
        if not len(cand):
            continue
        words = set(norm_name(s["name"]).split())
        overlap = [len(words & set(norm_name(w.at[k, "name"]).split())) for k in cand]
        k = (
            cand[int(np.argmax(overlap))]
            if max(overlap) > 0
            else cand[int(np.argmin(d[cand]))]
        )
        src = dict(s["sources"])
        label = f"WRI GPPD v1.3.0 ({w.at[k, 'name']}, {w.at[k, 'gppd_idnr']})"
        if pd.isna(s["capacity_mw"]):
            sites.at[i, "capacity_mw"] = float(w.at[k, "capacity_mw"])
            src["capacity_mw"] = label
        if pd.isna(s["fuel"]):
            sites.at[i, "fuel"] = str(w.at[k, "primary_fuel"]).lower()
            src["fuel"] = label
        if s["type"] == "other_power":
            sites.at[i, "type"] = WRI_FAMILY[w.at[k, "primary_fuel"]]
            src["type"] = label
        if not pd.isna(w.at[k, "commissioning_year"]):
            sites.at[i, "commissioning_year"] = int(w.at[k, "commissioning_year"])
            src["commissioning_year"] = label
        if pd.isna(s["status"]):
            sites.at[i, "status"] = "listed_operating_2021"
            src["status"] = label
        sites.at[i, "sources"] = src
    return sites


# ---------------------------------------------------------------------------- tiers


def tier_of(typ: str, area: float, cap) -> int | None:
    cap = None if pd.isna(cap) else float(cap)
    if typ in RENEWABLE:
        return None
    if typ == "coal_power":
        return 1
    if typ in ("steel", "cement", "refinery"):
        return (
            1 if area >= 0.3 else 2 if area >= 0.02 else 3
        )  # points (area 0): size unknown
    if typ in ("chemical_pharma", "fertilizer", "metal_alloy", "port"):
        return 1 if area >= 1.0 else 2 if area >= 0.05 else 3
    if typ == "gas_power":
        return 2
    if typ == "other_power":
        return 2 if cap and cap >= 50 else 3
    if typ == "industrial_estate":
        return 2
    if typ == "other_industry":
        return 2 if area >= 0.2 else 3
    return 3  # brick_kiln, wastewater


# ---------------------------------------------------------------------------- extras


def nearest_station(sites: pd.DataFrame, stations: pd.DataFrame) -> pd.DataFrame:
    d = haversine_km(sites["lat"].to_numpy()[:, None], sites["lon"].to_numpy()[:, None],
                     stations["latitude"].to_numpy()[None], stations["longitude"].to_numpy()[None])  # fmt: skip
    j = d.argmin(axis=1)
    return sites.assign(
        nearest_station_id=stations["station_id"].to_numpy()[j].astype("int64"),
        nearest_station_km=np.round(d[np.arange(len(sites)), j], 1),
    )


def no2_ratio(
    sites: pd.DataFrame, satellite: Path = PROCESSED_DIR / "satellite.parquet"
) -> pd.Series:
    """The site's cell's mean Sentinel-5P NO2 over the last NO2_DAYS days / the AP mean."""
    if not satellite.exists():
        return pd.Series(np.nan, index=sites.index)
    s = pd.read_parquet(satellite, columns=["date", "cell", "product", "value"])
    s = s[s["product"] == "no2"]
    s["date"] = pd.to_datetime(s["date"])
    s = s[s["date"] > s["date"].max() - pd.Timedelta(days=NO2_DAYS)]
    cell = s.groupby("cell")["value"].mean()
    return (sites["cell"].map(cell) / cell.mean()).round(2)


def clusters(
    sites: pd.DataFrame, places: pd.DataFrame
) -> tuple[pd.Series, pd.DataFrame]:
    """DBSCAN per family on tier 1-2 sites; returns each site's cluster id and the clusters."""
    from scipy.spatial import ConvexHull
    from sklearn.cluster import DBSCAN

    cid = pd.Series(pd.NA, index=sites.index, dtype="string")
    out = []
    towns = places[places["kind"].isin(["city", "town"])].reset_index(drop=True)
    fam = sites["type"].map(CLUSTER_FAMILIES)
    for family, g in sites[fam.notna() & sites["tier"].isin([1, 2])].groupby(fam):
        if len(g) < CLUSTER_MIN:
            continue
        xy = np.radians(g[["lat", "lon"]].to_numpy())
        labels = (
            DBSCAN(eps=CLUSTER_KM / 6371.0, min_samples=CLUSTER_MIN, metric="haversine")
            .fit(xy)
            .labels_
        )
        for lab in sorted(set(labels) - {-1}):
            m = g[labels == lab]
            lat0, lon0 = m["lat"].mean(), m["lon"].mean()
            ident = f"{family}-{len(out) + 1}"
            cid.loc[m.index] = ident
            # Outline: points OUTLINE_KM around each site, then their convex hull.
            kx = 111.32 * np.cos(np.radians(lat0))
            ang = np.linspace(0, 2 * np.pi, 16, endpoint=False)
            px = np.concatenate(
                [
                    (m["lon"].to_numpy() - lon0) * kx + OUTLINE_KM * np.cos(a)
                    for a in ang
                ]
            )
            py = np.concatenate(
                [
                    (m["lat"].to_numpy() - lat0) * 110.57 + OUTLINE_KM * np.sin(a)
                    for a in ang
                ]
            )
            hull = ConvexHull(np.column_stack([px, py]))
            ring = [
                [round(lon0 + px[v] / kx, 5), round(lat0 + py[v] / 110.57, 5)]
                for v in hull.vertices
            ]
            d = np.asarray(haversine_km(lat0, lon0, towns["lat"], towns["lon"]))
            t = int(np.argmin(d))
            out.append({"cluster_id": ident, "family": family, "n_sites": len(m),
                        "types": ",".join(sorted(m["type"].unique())), "lat": round(lat0, 5), "lon": round(lon0, 5),
                        "town": towns.at[t, "name"], "town_km": round(float(d[t]), 1),
                        "outline": json.dumps(ring), "site_ids": ",".join(m["osm_id"])})  # fmt: skip
    return cid, pd.DataFrame(out)


# ---------------------------------------------------------------------------- main


def main() -> pd.DataFrame:
    raw = in_ap(extract(), pd.read_parquet(PROCESSED_DIR / "grid_cells.parquet"))
    sites = build_sites(raw)
    print("classified:", sites["type"].value_counts().to_dict())
    sites = merge_duplicates(sites)
    wri = load_wri()
    sites = match_wri(sites, wri)
    sites = in_ap(sites, pd.read_parquet(PROCESSED_DIR / "grid_cells.parquet"))
    sites["tier"] = [
        tier_of(t, a, c)
        for t, a, c in zip(sites["type"], sites["area_km2"], sites["capacity_mw"])
    ]
    sites["renewable"] = sites["type"].isin(RENEWABLE)
    sites = nearest_station(sites, pd.read_parquet(PROCESSED_DIR / "stations.parquet"))
    sites["no2_ratio"] = no2_ratio(sites)
    cid, cl = clusters(sites, pd.read_parquet(PROCESSED_DIR / "news_places.parquet"))
    sites["cluster_id"] = cid
    sites["sources"] = sites["sources"].map(lambda s: json.dumps(s, ensure_ascii=False))
    sites["tier"] = sites["tier"].astype("Int64")
    sites["commissioning_year"] = sites["commissioning_year"].astype("Int64")
    sites = sites.sort_values(["type", "osm_id"]).reset_index(drop=True)
    sites.to_parquet(OUT, index=False)
    cl.to_parquet(OUT_CLUSTERS, index=False)
    print("after merging:", sites["type"].value_counts().to_dict())
    print("tiers:", sites["tier"].value_counts(dropna=False).to_dict())
    print(f"clusters: {len(cl)}")
    for c in cl.itertuples():
        print(
            f"  {c.family} near {c.town} ({c.town_km} km): {c.n_sites} sites, {c.types}"
        )
    return sites


if __name__ == "__main__":
    main()
