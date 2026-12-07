# Industries layer, v2 (17 Oct 2026)

**Why v2:** the first layer drew every power plant, solar parks included, and every industrial
area, with one icon and colour per kind, and said nothing about what a site is or emits.

**v2 design:**
- every site is classified by industry type;
- power plants are enriched from an open database;
- tiers decide what shows at each zoom;
- real clusters are found from the data;
- each site has a details card.

```bash
.venv/bin/python -m pipeline.industries   # ~30 s -> data/processed/industries.parquet, industry_clusters.parquet
```

**Code:**
- `pipeline/industries.py`;
- `backend/services/industries.py` (`GET /api/v1/industries`);
- `frontend/src/lib/industries.ts`;
- `components/IndustryPanel.tsx`;
- `LayersPanel.tsx` (legend);
- `MapView.tsx`.

**Tests:**
- `tests/test_industries.py`: classification, tiers, merging, WRI matching, clusters and
  the API;
- `npm run industries-check`: a browser check at state, district and city zoom, on a phone
  and a desktop, in English and Telugu.

## 1. Data and licences

| Source | What we take | Licence | Status |
|---|---|---|---|
| **OpenStreetMap** (Geofabrik South India, 9 Oct 2026) | Every site: location, area, name, type tags, `operator`, `plant:source`, `plant:output:electricity`, `product`, lifecycle tags | ODbL: credit "© OpenStreetMap contributors" | Used |
| **WRI Global Power Plant Database v1.3.0** (June 2021, final release) | Power plants: capacity (when OSM has none), fuel, commissioning year, "listed as operating in 2021" | **CC BY 4.0** (README of github.com/wri/global-power-plant-database) | **Used.** Downloaded 17 Oct to `data/raw/wri_gppd/<UTC stamp>/` from the repo's `output_database/` (v1.3.0 columns). No owner names for India |
| **Global Energy Monitor** (coal plant, steel plant, cement trackers) | Would give name, owner, capacity, fuel and status, by unit | GEM's download pages say the tracker data are **CC BY 4.0** unless noted | **Not used yet.** Each download needs a form with your name and email, which I can't submit for you. If you download the coal, steel and cement files into `data/raw/gem/`, I'll add a matcher |
| **SFI Global Cement Database** (Oxford Spatial Finance Initiative, Dryad doi:10.5061/dryad.6t1g1jx4f, version of Oct 2023) | Cement plants: owner, capacity, plant type | **CC0** (Dryad API) | **Not used yet.** Dryad refused automated downloads (401 from the API without a token, 403 on the web link). It can be downloaded in a browser into `data/raw/sfi_cement/` |
| SFI Global Iron and Steel Database | Steel plants | CC BY 4.0 | Needs a request form: same as GEM |

**Every field records its source** in `sources`, for example:
- `"capacity_mw": "WRI GPPD v1.3.0 (GAUTAMI CCCP, IND…)"`;
- `"type": "name/operator contains 'Cement'"`.

The card shows these under "Where each detail comes from".

## 2. Types

**Order of the rules** (first match wins; `classify()`):

1. **Power plants** (`power=plant`, or the older `man_made=power_plant` /
   `amenity=power_station`):
   - by `plant:source`: coal → coal power; gas, oil or diesel → gas/oil power;
     solar / wind / hydro → renewable; biomass or waste → other power;
   - else by name: "thermal", "TPP" → coal; "gas", "combined cycle" → gas;
   - else by the matched WRI fuel;
   - else "other power".
2. **`man_made=wastewater_plant`.**
3. **OSM `industrial=*`:** steelmaking, cement, refinery / petrochemical, chemical,
   fertilizer, port / container terminal, brickyard. Depots, warehouses, scrap yards,
   slaughterhouses, pump houses and storage are not shown.
4. **Names that say depot, godown, yard, shed, cold storage, bus, APSRTC, railway, tank,
   water or substation:** not shown. This rule exists because "APSRTC Bus Depot (Steel City)"
   had been typed as steel.
5. **Keywords in the name or operator:**
   - port / harbour / jetty → port;
   - refinery / petrochem → refinery;
   - fertiliser / urea → fertilizer;
   - cement → cement;
   - steel / ispat / sponge → steel;
   - ferro / alloy / alumin / smelter / metals → metals;
   - brick / kiln → brick kiln;
   - pharma / drugs / labs / chemical / life sciences, and big pharma names (Dr. Reddy's,
     Hetero, Aurobindo, Divi's, Laurus …) → chemical/pharma;
   - industrial estate / park / IDA / SEZ / APIIC / autonagar / MSME park → industrial
     estate.

   "Port" must be a whole word, so "Airport" and "Transport" don't match.
6. **Anything else:** `man_made=works`, rice mills, and named industrial areas of at least
   0.05 km² → other industry. Unnamed industrial areas of at least 0.2 km² → industrial
   estate/area. Smaller unnamed areas are dropped; they still count in the model's land-use
   features.

**Duplicates:** the same type and the same name (after removing Ltd, Pvt, India …) within
2 km are one site. The largest polygon is kept and missing fields are filled from the
others.

**Result:** 793 sites in AP.
- **Types:** 94 typed from their name, the rest from OSM tags.
- **Names:** 401 of the 793 are named.
- **Other fields:** 32 have an operator, 56 a capacity, and 16 were enriched from WRI.

| Type | Tier 1 | Tier 2 | Tier 3 |
|---|---|---|---|
| Coal power | 12 | – | – |
| Gas / oil power | – | 10 | – |
| Steel | 3 | 3 | 1 |
| Cement | 3 | 4 | 2 |
| Refinery / petrochemical | 2 | 1 | 1 |
| Fertilizer | – | – | 1 |
| Chemical / pharma | 3 | 25 | 28 |
| Metals / ferro-alloys | 1 | 6 | 1 |
| Port / coal handling | 3 | 4 | 1 |
| Brick kiln | – | – | 16 |
| Industrial estate / area | – | 152 | – |
| Wastewater | – | – | 44 |
| Other industry | – | 38 | 260 |
| Other power | – | – | 8 |
| **All** | **27** | **243** | **363** |

**Renewables:** 160 sites (145 solar, 15 hydro). They have no tier and get their own switch
("Renewables", off by default).

## 3. Tiers and zoom

| Tier | Rule (`tier_of`) | Shown from |
|---|---|---|
| 1 major | Coal power. Steel, cement or refinery mapped at ≥ 0.3 km². Chemical/pharma, fertilizer, metals or port at ≥ 1 km² | the state view |
| 2 medium | Gas power. Steel / cement / refinery at 0.02–0.3 km². Chemical, fertilizer, metals or port at 0.05–1 km². Industrial estates. Other industry at ≥ 0.2 km². Other power ≥ 50 MW | zoom 9 (district) |
| 3 small | Brick kilns, wastewater, small units, points without an area | zoom 11 (city) |

**Size and capacity:**
- Mapped area is the only size we have for non-power sites, so tiers use it. A big plant
  mapped only as a point (e.g. "KCP cement") lands in tier 3. That's a limit of the data.
- **Tier-1 power plants are sized by capacity:** 16 px plus up to 12 px at 2,400 MW. Other
  tier-1 sites are 22 px, tier 2 16 px, tier 3 12 px.

## 4. Clusters

**Rule (decided before looking at the map, `clusters()`):** DBSCAN with haversine distance on
tier 1–2 sites of one family. A cluster needs at least 3 sites, each within 15 km of another
site of the cluster.

**Families:** coal power · gas power · steel + metals · cement · chemical/pharma + fertilizer
+ refinery · ports. Industrial estates and "other industry" are not clustered, because their
type says too little.

**Outline and label:**
- The outline is the convex hull of circles of 2 km around the member sites.
- The label is the nearest city or town in our gazetteer (`news_places.parquet`).

**Why 15 km** (cluster count, the same data):

| Distance | Clusters | What changes |
|---|---|---|
| 5 km | 4 | |
| 10 km | 6 | Nellore's coal plants form two pairs 14 km apart: no cluster |
| **15 km** | **7** (8 after adding the pharma names) | Adds the Krishnapatnam coal cluster |
| 20 km | 6 | The Parawada and Atchutapuram pharma estates merge into one |
| 25 km | 7 | Larger merges |

So 15 km is the smallest distance that keeps Nellore's four coal plants together, and it
still keeps the two separate pharma estates apart.

**Clusters found:**

| Cluster | Sites | Label (nearest town) |
|---|---|---|
| Chemical / pharma (JN Pharma City, Ramky Pharma City, Parawada) | 14 | near Old Gajuwaka (12.9 km) |
| Chemical / pharma (Atchutapuram SEZ) | 6 | near Elamanchilli (13.8 km) |
| Chemical / pharma (Pydibhimavaram) | 3 | near Pydibheemavaram |
| Steel / metals (Atchutapuram) | 3 | near Elamanchilli |
| Coal power (Simhadri, Hinduja Vizag, 2 captive plants in the steel plant) | 4 | near Old Gajuwaka |
| Coal power (Krishnapatnam: SDSTPS, Sembcorp, Simhapuri, Meenakshi) | 4 | near Nellore (24 km) |
| Gas power (Rajahmundry area: GREL, Vemagiri, Jegurupadu, Vijjeswaram) | 4 | near Rajamahendravaram |
| Ports (Visakhapatnam port and container terminals) | 4 | near Visakhapatnam |

**Label limits:**
- Some labels name a town 13–24 km away, because villages such as Parawada or Muthukur are
  not in our gazetteer.
- Labels that would overlap at low zoom are skipped, biggest clusters first. Zooming in
  shows them.
- A tap on a label zooms in on the cluster.

## 5. Map and details card

**Icons:** one shape and colour per type, with a white outline. The open site gets a dark
outline.
- **Shapes:** a cooling tower (coal), a flame (gas), an I-beam (steel), a silo (cement), a
  column and tank (refinery), a sprout (fertilizer), a flask (chemical/pharma), an ingot
  (metals), an anchor (port), bricks, a factory roof (estate), a drop (wastewater), a square
  (other).
- **Legend:** in the Layers box, with the zoom and cluster rules.

**The card** (tap a site) shows:
- **What the site is:** name, type and tier; operator, capacity, fuel, status (under
  construction / disused / "listed as operating (WRI, 2021)" / unknown), commissioning year,
  product and mapped area, whichever are known.
- **Its cluster,** if it is part of one.
- **Typical pollutants for this kind of industry,** marked "general for the industry, not
  measured at this site", with the source:

  | Type | Pollutants | Source |
  |---|---|---|
  | Coal power | PM, SO₂, NOx, mercury | MoEFCC notification S.O. 3305(E), 7 Dec 2015 (limits for thermal power plants) |
  | Gas / oil power | NOx, CO | US EPA AP-42 §3.1 |
  | Other power (biomass) | PM, NOx, CO | AP-42 §1.6 |
  | Steel | PM, SO₂, NOx, CO; VOCs from coke ovens | AP-42 §12.2, §12.5 |
  | Cement | PM (dust), NOx, SO₂ | AP-42 §11.6 |
  | Refinery | SO₂, NOx, VOCs, CO, PM | AP-42 §5.1 |
  | Fertilizer | ammonia, PM (urea dust), NOx | AP-42 §8.1, §8.2 |
  | Chemical / pharma | VOCs from solvents; boiler PM, SO₂ | AP-42 ch. 6 |
  | Metals / ferro-alloys | PM, CO, SO₂ | AP-42 §12.4 |
  | Port / coal handling | dust from coal and ore (PM); ship and truck exhaust | AP-42 §13.2.4 |
  | Brick kiln | PM, black carbon, CO, SO₂ | AP-42 §11.3 |
  | Wastewater | H₂S, ammonia, VOCs (odour) | AP-42 §4.3 |
  | Estates, other industry | depends on the units | none given |

- **The nearest air station,** with its distance and a button to open it.
- **Satellite NO₂ there ÷ the AP average:** Sentinel-5P, mean of the last 365 days over the
  site's ~36 km² hexagon. The note says traffic and towns add NO₂ too. Example: Dr Narla Tata
  Rao (Vijayawada) is 3.8 × the AP average, which is the plant and the city together.
- **Estimated PM2.5 there** for the day shown.
- **"Where each detail comes from"** and "may be incomplete or out of date".

Everything is in English and Telugu. Names of sites and places stay as they are.

**API:** `GET /api/v1/industries?date=` returns sites and clusters. The response is 370 KB,
33 KB gzipped.

## 6. Big industries we expected but could not find (or found only partly)

**Not in OSM at all** (no object with the name; the GEM / SFI files would add them):
- **Cement in Rayalaseema and Palnadu:** Penna Cement (Tadipatri), Bharathi Cement (Kadapa),
  Zuari (Yerraguntla), Ramco (Jayanthipuram), Chettinad, Sagar and JSW cement. OSM has
  Ultratech, Dalmia, "AP Cement Works", Andhra Cements and Sri Chakra; KCP is only a point.
- **Fertilizers at Kakinada:** Coromandel International and Nagarjuna Fertilizers. Only one
  small "Jaya Lakshmi Fertilisers" point exists.
- **Kakinada port** (deep-water and anchorage ports).
- **Andhra Pradesh Paper Mills** (Rajahmundry).
- **Sri City** as an estate (only a logistics park inside it).

**Mapped too small or untyped:**
- **Gangavaram Port:** only a 0.03 km² substation carries the name, so it is tier 3.
- **East Coast Energies** (Bhavanapadu, a stalled 1,320 MW coal project): OSM gives no
  source, so it is "other power", tier 3.
- **The Visakhapatnam port's main area** is an unnamed `industrial=port` polygon (tier 1,
  shown as unnamed).

**Other:**
- **Status:** OSM rarely says whether a plant runs; WRI's "operating" is from 2021.
- **Telangana's** cement belt (Nalgonda) and its plants near the border are outside AP's
  grid, so they are not shown.

## Limits

1. **No emissions data.** Types, tiers and pollutants say what kind of source a site is, not
   how much it emits. Tiers use mapped area, which is only a rough proxy for size.
2. **OSM coverage is uneven:** Visakhapatnam and the Krishna delta are mapped in detail,
   Rayalaseema much less.
3. **Name keywords can misfire:** "Rise group of institutions" is tagged industrial in OSM
   and becomes "other industry". Corrections belong in OSM, or in a small override list if
   we need one.
4. **Next:**
   - add GEM and SFI once they're downloaded;
   - add CPCB's list of 17 categories of highly polluting industries if a usable file
     exists;
   - use tier-1 sites as model features (distance, upwind).
