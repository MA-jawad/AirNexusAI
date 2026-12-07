// Response shapes of the API (backend/models/schemas.py). Times are UTC ISO strings.
// An hour is labelled by its start (time_utc); the AQI at time_utc uses data up to until_utc.

export type StationStatus = "active" | "stale" | "no_data";

export interface AqiPoint {
  time_utc: string;
  until_utc: string;
  aqi: number | null;
  aqi_display: string | null; // "500+" above 500
  category: string | null;
  prominent: string | null;
  reason: string | null;
}

export interface Station {
  id: number;
  name: string;
  station: string;
  city: string;
  lat: number;
  lon: number;
  status: StationStatus;
  first_hour_utc: string | null;
  last_reading_utc: string | null;
  /** `latest` is the current AQI (a reporting station can lack one for some hours). */
  aqi_current: boolean;
  latest: AqiPoint | null;
}

export interface StationList {
  reference_utc: string | null;
  stale_after_hours: number;
  stations: Station[];
}

export interface Status {
  now_utc: string;
  latest_data_utc: string | null;
  latest_data_age_hours: number | null;
  feed_delayed: boolean;
  stations_active: number;
  stations_stale: number;
  notice: string | null;
  source: string;
}

export interface Series {
  station_id: number;
  start_utc: string;
  end_utc: string;
  times_utc: string[];
  units: Record<string, string>;
  values: Record<string, (number | null)[]>;
  aqi: (number | null)[];
  sub_index: Record<string, (number | null)[]>;
  prominent: (string | null)[];
}

export interface StationAqi {
  id: number;
  aqi: number | null;
  aqi_display: string | null;
  category: string | null;
  prominent: string | null;
}

export interface AqiAt {
  time_utc: string;
  until_utc: string;
  stations: StationAqi[];
}

export interface AqiFrames {
  start_utc: string;
  end_utc: string;
  times_utc: string[];
  station_ids: number[];
  aqi: (number | null)[][];
}

/** Estimated PM2.5 between stations (IDW preview): cells once, values per day. */
export interface GridCells {
  h3_resolution: number;
  h3: string[];
  /** Each cell's outline, [lon, lat] points; same order as `h3` and every day's arrays. */
  boundary: [number, number][][];
}

export interface GridDay {
  /** IST date of the daily mean, YYYY-MM-DD. */
  date: string;
  n_stations: number;
  pm25: number[];
  /** Index into CATEGORIES: the CPCB category of the value as a PM2.5 sub-index. */
  category: number[];
  /** More than far_km from the nearest reporting station. */
  far: boolean[];
}

export interface GridDays {
  method: string;
  far_km: number;
  min_stations: number;
  categories: string[];
  first_date: string;
  last_date: string;
  days: GridDay[];
}

export interface StationForecast {
  station_id: number;
  pm25_forecast: number;
  pm25_now: number | null;
  /** CPCB category of the forecast as a PM2.5 sub-index ("Good" ...). */
  category: string;
  wind_speed: number | null;
  /** Direction the wind comes from (°). */
  wind_direction: number | null;
  /** Direction the wind blows towards (°): the arrow. */
  wind_to: number | null;
}

export interface ForecastSet {
  horizon_h: number;
  issued_utc: string;
  data_until_utc: string;
  valid_utc: string;
  valid_until_utc: string;
  model: string;
  weather_source: string;
  stations: StationForecast[];
}

export type IndustryType =
  | "coal_power" | "gas_power" | "other_power" | "steel" | "cement" | "refinery" | "fertilizer"
  | "chemical_pharma" | "metal_alloy" | "port" | "brick_kiln" | "industrial_estate"
  | "wastewater" | "other_industry" | "solar" | "wind" | "hydro";

/** One industrial site (docs/industries.md); `sources` says where each field comes from. */
export interface IndustrySite {
  osm_id: string;
  type: IndustryType;
  /** 1 major, 2 medium / estates, 3 small; null for renewables. */
  tier: number | null;
  renewable: boolean;
  name: string | null;
  operator: string | null;
  capacity_mw: number | null;
  fuel: string | null;
  /** construction, disused, listed_operating_2021 (WRI) or null (unknown). */
  status: string | null;
  commissioning_year: number | null;
  product: string | null;
  lat: number;
  lon: number;
  area_km2: number;
  sources: Record<string, string>;
  /** Estimated daily PM2.5 of the site's hexagon, and its CPCB category. */
  pm25: number | null;
  category: string | null;
  nearest_station_id: number;
  nearest_station_km: number;
  /** Satellite NO2 of its hexagon (12-month mean) / the AP mean. */
  no2_ratio: number | null;
  cluster_id: string | null;
}

/** A cluster of 3+ tier-1/2 sites of one family (DBSCAN, 15 km). */
export interface IndustryCluster {
  cluster_id: string;
  family: "coal_power" | "gas_power" | "steel_metal" | "cement" | "chemical" | "port";
  n_sites: number;
  types: string[];
  lat: number;
  lon: number;
  town: string;
  town_km: number;
  /** [lon, lat] ring. */
  outline: number[][];
  site_ids: string[];
}

export interface IndustrySet {
  date: string | null;
  sites: IndustrySite[];
  clusters: IndustryCluster[];
}

/** Smooth PM2.5 surface: one day of the estimate kriged onto a lon/lat raster. */
export interface Heatmap {
  date: string;
  /** "forecast": a preview built from the station forecasts (date = its base estimate). */
  kind?: "estimate" | "forecast";
  horizon_h?: number | null;
  valid_utc?: string | null;
  method: string;
  estimate: string;
  /** The estimate uses stations + satellite: the newest satellite day it used. */
  satellite_day?: string | null;
  weather_forecast?: boolean;
  n_stations: number;
  west: number;
  south: number;
  east: number;
  north: number;
  width: number;
  height: number;
  pm25_min: number;
  pm25_max: number;
  /** base64 uint8, row-major from the north-west: 0 outside AP, else 1 + PM2.5 (µg/m³). */
  pm25: string;
  /** base64 uint8: 1 = more than 50 km from a reporting station. */
  far: string;
  first_date: string;
  last_date: string;
}

export interface Trend {
  by: "all" | "city" | "station";
  freq: "day" | "week" | "month";
  min_hours: number;
  labels: string[];
  series: { key: string; name: string; values: (number | null)[] }[];
}

export interface Completeness {
  start: string;
  end: string;
  days: number;
  stations: {
    id: number;
    city: string;
    station: string;
    first_day: string | null;
    pct_period: number | null;
    pct_since_start: number;
    /** % of each day's 24 hours with a valid PM2.5; null before the station started. */
    daily: (number | null)[];
  }[];
}

export interface Outliers {
  parameter: string;
  flags: string[];
  invalid: string[];
  descriptions: Record<string, string>;
  stations: { id: number; city: string; station: string; hours: number; counts: Record<string, number> }[];
}

/** 10-m wind on a 0.05° grid over AP (columns), plus each station's wind. */
export interface WindField {
  mode: "hour" | "day" | "forecast";
  time_utc: string | null;
  date: string | null;
  horizon_h: number | null;
  source: string;
  n_sources: Record<string, number>;
  step_deg: number;
  lat: number[];
  lon: number[];
  speed: number[];
  /** Degrees the wind comes FROM. */
  direction: number[];
  mean: { speed: number; direction: number } | null;
  stations: { station_id: number; speed: number; direction: number }[];
}

/** NASA FIRMS fire detections of one IST day (GeoJSON). */
export interface FireCollection {
  type: "FeatureCollection";
  date: string | null;
  first_date: string | null;
  last_date: string | null;
  count: number;
  count_in_ap: number;
  features: {
    type: "Feature";
    geometry: { type: "Point"; coordinates: [number, number] };
    properties: { date: string; lat: number; lon: number; frp: number; confidence: string; source: string; acq_utc: string; daynight: string; in_ap: boolean };
  }[];
}

export type SatelliteProduct = "no2" | "so2" | "co" | "aod";

/** A satellite product averaged on the AP grid cells for one day (GeoJSON polygons). */
export interface SatelliteCollection {
  type: "FeatureCollection";
  date: string;
  product: SatelliteProduct;
  name: string;
  unit: string;
  source: string;
  cells_with_value: number;
  value_p2: number;
  value_p98: number;
  dates: string[];
  features: {
    type: "Feature";
    geometry: { type: "Polygon"; coordinates: [number, number][][] };
    properties: { date: string; product: string; value: number; source: string };
  }[];
}

// ------------------------------------------------------------ route planner (v2): trips

/** A place from the address search (Photon, OpenStreetMap). */
export interface Place {
  name: string;
  detail: string;
  lat: number;
  lon: number;
  kind: string | null;
}

export type TripMode = "car" | "two_wheeler" | "bus" | "walk" | "cycle";
export type RouteKind = "fastest" | "balanced" | "cleanest";

export interface TripRequest {
  points: { lat: number; lon: number; label?: string | null }[];
  mode: TripMode;
  lambda: number;
  /** Departure (ISO, UTC); omitted = now. */
  depart?: string;
}

/** A stretch of a route in one grid cell (or outside the grid: no estimate). */
export interface TripRun {
  start: number;
  end: number;
  pm25: number | null;
  source: "forecast" | "typical" | "none";
}

export interface TripLeg {
  time_minutes: number;
  distance_km: number;
  exposure: number;
  arrive_utc: string;
}

export interface TripRoute {
  time_minutes: number;
  distance_km: number;
  /** Mode factor x Σ PM2.5 x hours (µg/m³·h): the PM2.5 breathed over the trip. */
  exposure: number;
  mean_pm25: number;
  breathed_pm25: number;
  no_estimate_km: number;
  no_estimate_share: number;
  forecast_share: number;
  arrive_utc: string;
  same_as: RouteKind | null;
  legs: TripLeg[];
  /** [lon, lat] points. */
  polyline: [number, number][];
  runs: TripRun[];
  /** [lat, lon] stops and shaping points for Google Maps, in order. */
  google_waypoints: [number, number][];
  /** km on busy roads (OSM motorway, trunk, primary, secondary) and their polyline ranges. */
  busy_km: number;
  busy: [number, number][];
  /** km on a street-scale city surface. */
  city_km: number;
  /** Walk/cycle: exposure if quiet streets had ambient air / were as bad as busy roads. */
  exposure_low: number | null;
  exposure_high: number | null;
}

export interface TripPlan {
  mode: TripMode;
  mode_factor: number;
  lambda: number;
  depart_utc: string;
  base_date: string;
  satellite_day?: string | null;
  weather_forecast?: boolean;
  typical_cycle: boolean;
  forecast_issued_utc: string | null;
  forecast_until_utc: string | null;
  candidates: number;
  fastest: TripRoute;
  balanced: TripRoute;
  cleanest: TripRoute;
  note: string;
  /** Walk/cycle: busy roads and quiet streets get different factors. */
  street_level: boolean;
  quiet_factor: number | null;
  /** Walk/cycle: the route with the least busy road. */
  quiet: TripRoute | null;
}

/** Street-scale estimated PM2.5 for a city with several stations (~330 m cells). */
export interface CitySurface {
  city: string;
  date: string;
  lat0: number;
  lon0: number;
  step: number;
  nx: number;
  ny: number;
  /** Row-major from the south-west. */
  values: (number | null)[];
  n_stations: number;
}

export interface CitySurfaceSet {
  note: string;
  cities: CitySurface[];
}

export interface DepartureScore {
  depart_utc: string;
  fastest: number;
  balanced: number;
  cleanest: number;
  forecast_share: number;
}

export interface BestTimes {
  mode: TripMode;
  lambda: number;
  start_utc: string;
  step_minutes: number;
  /** False: no forecast covers this trip now, so no timing advice (options, best and top are empty). */
  advice_available: boolean;
  /** Why there is no advice (null when there is). */
  no_advice_reason?: "no_forecast" | "trip_too_long" | "too_few_departures" | null;
  options: DepartureScore[];
  best: { kind: RouteKind; depart_utc: string; exposure: number; saving_pct: number }[];
  /** Per route kind, up to 2 best departures (>= 5 % less, >= 3 h apart); none: leaving now is fine. */
  top?: { kind: RouteKind; depart_utc: string; exposure: number; saving_pct: number }[];
  base_date: string;
  satellite_day?: string | null;
  weather_forecast?: boolean;
  forecast_until_utc: string | null;
}

/** CAMS model PM2.5 at the stations for one hour (the fallback while the feed is old). */
export interface CamsSet {
  time_utc: string;
  until_utc: string;
  fetched_utc: string;
  corrected: boolean;
  label: string;
  credit: string;
  stations: { station_id: number; pm25: number; pm25_raw: number; pm10_raw: number | null }[];
}

/** One line of the News & Updates page. */
export interface NewsItem {
  id: string;
  type: "news" | "update";
  category: "feed" | "aqi" | "station" | "fire" | "forecast" | "news";
  title: string;
  detail: string | null;
  time_utc: string;
  source: string;
  link: string | null;
  place: string | null;
  district: string | null;
  lat: number | null;
  lon: number | null;
  /** Updates: the text template (upd.<template>.*) and its values (*_utc: ISO times). */
  template: string | null;
  params: Record<string, string>;
}

export interface NewsSet {
  now_utc: string;
  items: NewsItem[];
  districts: string[];
}

/** "Ask AP Air" (docs/assistant.md). Cards come from the tools, never from the model's text. */
export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
}
export interface ChatCard {
  type: "aqi" | "forecast" | "route" | "best_time" | "news" | "stations";
  map_link?: string;
  google_link?: string;
  [key: string]: unknown;
}
export interface ChatReply {
  answer: string;
  cards: ChatCard[];
  sources: string[];
  tool_calls: { name: string; arguments: Record<string, unknown> }[];
  data_notes: string[];
  numbers_checked: boolean;
  model: string;
  seconds: number;
}
