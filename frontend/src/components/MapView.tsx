import { COORDINATE_SYSTEM, type PickingInfo } from "@deck.gl/core";
import { BitmapLayer, GeoJsonLayer, IconLayer, PathLayer, PolygonLayer, ScatterplotLayer, TextLayer } from "@deck.gl/layers";
import { MapboxOverlay, type MapboxOverlayProps } from "@deck.gl/mapbox";
import * as maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import workerCode from "maplibre-gl/dist/maplibre-gl-worker.mjs?raw";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  Map as MapLibre,
  Marker,
  NavigationControl,
  useControl,
  type MapRef,
} from "react-map-gl/maplibre";
import type { CamsSet, CitySurfaceSet, FireCollection, ForecastSet, IndustryCluster, IndustrySet, IndustrySite, SatelliteCollection, Station, StationForecast, TripPlan, TripRun, WindField } from "../api/types";
import { aqiText, CATEGORIES, categoryOf, NO_DATA, rgb, type Category, type RGB } from "../lib/aqi";
import { AP_BOUNDS, BASEMAP_STYLE, isPhone, pointsBounds } from "../lib/basemap";
import { canonicalKind, durationText, kindName, ROUTE_ORDER, ROUTE_STYLES, type RouteKind } from "../lib/routes";
import { cityCanvas, pm25Name, rampColor, valueAt, type Surface } from "../lib/heatmap";
import { fireRadius, satColor } from "../lib/satellite";
import { formatIST, untilOf } from "../lib/time";
import { catName, currentLang, tr } from "../i18n";
import { isSet, placeBadge, placeRole, stationLabel, type TripPlace } from "../lib/trip";
import { compass, gridArrows, strideFor, windColor, type WindArrow } from "../lib/wind";
import { CLUSTER_COLOR, clusterBounds, hexRgb, maskIcon, siteSize, TYPE_STYLE, visibleSites } from "../lib/industries";
import type { Key } from "../i18n";
import PinBadge from "./PinBadge";

// MapLibre looks for its tile worker next to its own file, which Vite moves when bundling,
// and in dev Vite adds browser-only code to that file. So hand MapLibre the worker's
// untouched source as a blob URL (works the same in `npm run dev` and in the build).
// The map below gets this same MapLibre instance via `mapLib`; otherwise react-map-gl
// loads its own copy, which would not know the worker URL.
maplibregl.setWorkerUrl(
  URL.createObjectURL(new Blob([workerCode], { type: "text/javascript" })),
);

const LABEL_ZOOM = 8; // from this zoom dots grow and show their AQI number
export const CITY_ZOOM = 11; // street-scale city surfaces from this zoom
const BUSY_RED: [number, number, number, number] = [190, 18, 60, 235];
const OUTLINE: RGB = [17, 24, 39];
// Part of the screen not covered by the station panel: bottom sheet (55 % of the height,
// above the time bar) on phones, left sidebar (w-96 + margins) on wider screens.
const SHEET_SHARE = 0.55;
const SIDEBAR_PX = 408;
// MapLibre's attribution line above the time bar on phones (two lines until the first drag).
const ATTRIBUTION_PX = 44;
const PLANNER_PX = 400; // the route planner on the right of wide screens (w-[23.5rem] + margin)
const NO_ESTIMATE: RGB = [156, 163, 175]; // grey: stretches outside AP, no PM2.5 estimate
const NO_ESTIMATE_LABEL_KM = 8; // label "no estimate" on grey stretches at least this long

/** One stretch of the picked route, drawn in the colour of its PM2.5. */
interface RunPath extends TripRun {
  path: [number, number][];
  km: number;
}

function runPaths(polyline: [number, number][], runs: TripRun[]): RunPath[] {
  return runs.map((r) => {
    const path = polyline.slice(r.start, r.end + 1);
    let km = 0;
    for (let i = 1; i < path.length; i++) {
      const [a, b] = [path[i - 1], path[i]];
      km += Math.hypot((b[0] - a[0]) * 107, (b[1] - a[1]) * 111);
    }
    return { ...r, path, km };
  });
}

const canonical = (trip: TripPlan, kind: RouteKind): RouteKind => canonicalKind(trip, kind);

export interface MapTap {
  lat: number;
  lon: number;
  label?: string;
  stationId?: number;
}

/** What one station shows on the map: its AQI at the chosen time, or in the forecast view
 * its PM2.5 forecast (neither = grey). */
interface Dot {
  station: Station;
  aqi: number | null;
  fc?: StationForecast | null;
}

function dotCategory(d: Dot): Category | null {
  if (d.fc) return CATEGORIES.find((c) => c.name === d.fc!.category) ?? null;
  return d.aqi != null ? categoryOf(d.aqi) : null;
}

function dotText(d: Dot): string {
  return d.fc ? String(Math.round(d.fc.pm25_forecast)) : aqiText(d.aqi!);
}

// Wind arrow (points up = north before rotation); a mask icon, so deck.gl colours it.
const ARROW_ICON = {
  url:
    "data:image/svg+xml;charset=utf-8," +
    encodeURIComponent(
      '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><path d="M32 3 L54 31 L39 31 L39 61 L25 61 L25 31 L10 31 Z" fill="#fff"/></svg>',
    ),
  width: 64,
  height: 64,
  mask: true,
};
const ARROW_INK: RGB = [30, 41, 59];

// CAMS model values: a diamond, so they never look like the measured station dots.
const DIAMOND_ICON = maskIcon("M32 2 L62 32 L32 62 L2 32 Z");
// One silhouette per industry type (lib/industries.ts), drawn white for the halo and in the
// type's colour on top.
const TYPE_ICONS = Object.fromEntries(Object.entries(TYPE_STYLE).map(([k, v]) => [k, maskIcon(v.path)]));

const gridArrowSize = (a: WindArrow) => Math.min(11 + 2.5 * a.speed, 22);
const stationArrowSize = (a: WindArrow) => Math.min(24 + 4 * a.speed, 46);
const COMPASS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];

/** Arrow size (px) and opacity grow with wind speed. */
function arrowSize(speed: number): number {
  return Math.min(16 + 7 * speed, 44);
}
function arrowAlpha(speed: number): number {
  return Math.round(Math.min(110 + 50 * speed, 255));
}

// deck.gl layers (station dots now, H3 hexagons later) drawn on top of the MapLibre map,
// sharing its camera.
export function DeckOverlay(props: MapboxOverlayProps) {
  const overlay = useControl(() => new MapboxOverlay(props));
  overlay.setProps(props);
  return null;
}

/**
 * Latest view (time = null): each station's latest AQI, grey when stale.
 * Past view: the AQI of that hour from the frames; stations not running then are left out.
 */
function makeDots(stations: Station[], time: string | null, frameAqi: Map<number, number | null> | null): Dot[] {
  if (time == null || frameAqi == null) {
    return stations.map((s) => ({
      station: s,
      aqi: s.aqi_current ? (s.latest?.aqi ?? null) : null,
    }));
  }
  const t = Date.parse(time);
  return stations
    .filter((s) => s.first_hour_utc && s.last_reading_utc && Date.parse(s.first_hour_utc) <= t && t <= Date.parse(s.last_reading_utc))
    .map((s) => ({ station: s, aqi: frameAqi.get(s.id) ?? null }));
}

const TOOLTIP_STYLE = {
  backgroundColor: "#ffffff",
  color: "#111827",
  fontSize: "12px",
  lineHeight: "1.4",
  padding: "6px 8px",
  borderRadius: "8px",
  boxShadow: "0 2px 8px rgba(0,0,0,0.15)",
};

interface Props {
  stations: Station[];
  /** Forecast view: stations coloured by forecast PM2.5, with wind arrows (null = current). */
  forecast: ForecastSet | null;
  /** Industrial sites layer, or null when switched off. */
  industries: IndustrySet | null;
  /** Street-scale city surfaces (drawn from zoom CITY_ZOOM), or null. */
  citySurface?: CitySurfaceSet | null;
  /** Walk/cycle: draw the quiet-street route as the chosen one. */
  tripQuiet?: boolean;
  /** Show solar, wind and hydro plants (their own switch). */
  renewables?: boolean;
  /** The industrial site whose card is open, and the tap that opens one. */
  industryId?: string | null;
  onIndustry?: (site: IndustrySite | null) => void;
  /** Wind vectors (grid + stations), or null when switched off. */
  wind: WindField | null;
  /** NASA FIRMS fire detections of the day, or null when switched off. */
  fires: FireCollection | null;
  /** Satellite product on the grid cells, or null when switched off. */
  satellite: SatelliteCollection | null;
  /** Smooth estimated-PM2.5 surface under everything else, or null when off / no estimate. */
  surface: Surface | null;
  /** Route planner: the three routes (null: none), the one picked (drawn in PM2.5 colours),
   *  the trip's places as draggable pins (null: planner closed). */
  trip: TripPlan | null;
  tripPick: RouteKind;
  onTripPick: (kind: RouteKind) => void;
  tripPlaces: TripPlace[] | null;
  onPlaceMove: (index: number, lat: number, lon: number) => void;
  /** Planner open: a tap on the map (or a station) offers it as a place of the trip. */
  onMapTap: ((tap: MapTap) => void) | null;
  /** A tap on a trip pin removes that place. */
  onPlaceRemove: (index: number) => void;
  /** CAMS model PM2.5 at the stations (fallback while the feed is old), or null. */
  cams?: CamsSet | null;
  /** The map's centre and zoom after each move (biases the address search). */
  onView?: (v: { lat: number; lon: number; zoom: number }) => void;
  /** Selected past hour (UTC label of an IST clock hour), or null for the latest data. */
  time: string | null;
  /** AQI per station at `time` (from the frames), or null in the latest view. */
  frameAqi: Map<number, number | null> | null;
  /** Pixels covered by the header (top) and the time bar (bottom). */
  topInset: number;
  bottomInset: number;
  selectedId: number | null;
  onSelect: (id: number | null) => void;
}

export default function MapView({ stations, forecast, industries, citySurface = null, tripQuiet = false, renewables = false, industryId = null, onIndustry, wind, fires, satellite, surface, trip, tripPick, onTripPick, tripPlaces, onPlaceMove, onPlaceRemove, onMapTap, onView, cams = null, time, frameAqi, topInset, bottomInset, selectedId, onSelect }: Props) {
  const mapRef = useRef<MapRef>(null);
  const pinDragged = useRef(0); // when a trip pin was last dragged
  const pinPressed = useRef(0); // when a trip pin was last pressed (its tap is not a map tap)
  const phone = useMemo(isPhone, []);
  const [loaded, setLoaded] = useState(false);
  const [labels, setLabels] = useState(false);
  const [zoom, setZoom] = useState(6);
  const [height, setHeight] = useState(0); // the map's height: re-frame phones when it changes
  const userMoved = useRef(false);
  const movedSinceFit = useRef(false); // the user moved the map after the last route fit
  const fittedTrip = useRef<string | null>(null);

  // Phones: frame the stations rather than all of AP. The stations span almost AP's full
  // width, so on a narrow screen the zoom barely changes; what matters is placing them just
  // under the header and above the time bar (and MapLibre's attribution line). The panels
  // may cover part of AP, but at least 40 % of the map's height stays for the stations:
  // otherwise tall panels squeeze the free band so much that the map zooms out to all of Asia.
  // Re-frame while the header or the map's height still change, until the user moves the map.
  useEffect(() => {
    const map = mapRef.current;
    if (!phone || !loaded || !map || stations.length === 0 || userMoved.current) return;
    const h = map.getContainer().clientHeight;
    const bottom = Math.min(bottomInset + 12 + ATTRIBUTION_PX, Math.round(h * 0.35));
    const top = Math.max(8, Math.min(topInset + 8, Math.round(h * 0.6) - bottom));
    map.fitBounds(pointsBounds(stations, 0.1), {
      padding: { top, bottom, left: 12, right: 12 },
      duration: 0,
    });
  }, [phone, loaded, stations, topInset, bottomInset, height]);

  // A selected station hidden behind the panel slides into the free part of the map.
  const selected = stations.find((s) => s.id === selectedId);
  useEffect(() => {
    const map = mapRef.current;
    if (!loaded || !map || !selected) return;
    userMoved.current = true; // stop phone re-framing once the user picked a station
    const { clientWidth: w, clientHeight: h } = map.getContainer();
    const free = phone
      ? { left: 0, right: w, top: topInset, bottom: h - bottomInset - h * SHEET_SHARE }
      : { left: SIDEBAR_PX, right: w, top: 0, bottom: h - bottomInset };
    const p = map.project([selected.lon, selected.lat]);
    const margin = 24;
    if (p.x < free.left + margin || p.x > free.right - margin || p.y < free.top + margin || p.y > free.bottom - margin) {
      map.easeTo({
        center: [selected.lon, selected.lat],
        offset: [(free.left + free.right - w) / 2, (free.top + free.bottom - h) / 2],
        duration: 500,
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected?.id, loaded]);

  // New routes (other places, stops or mode): show all of them in the part of the map the
  // planner leaves free (phones: above the sheet, at least 35 % of the height). On phones the
  // sheet changes size too: frame again, unless the user has moved the map since.
  const tripKey = trip
    ? `${trip.mode}-` + ROUTE_ORDER.map((k) => `${trip[k].distance_km}:${trip[k].polyline.length}`).join("-")
    : null;
  useEffect(() => {
    const map = mapRef.current;
    if (!loaded || !map || !trip) return;
    if (fittedTrip.current === tripKey && movedSinceFit.current) return;
    fittedTrip.current = tripKey;
    movedSinceFit.current = false;
    userMoved.current = true;
    const pts = ROUTE_ORDER.flatMap((k) => trip[k].polyline);
    const lons = pts.map((p) => p[0]);
    const lats = pts.map((p) => p[1]);
    const { clientWidth: w, clientHeight: h } = map.getContainer();
    const bottom = Math.min(bottomInset + 16, Math.round(h * 0.65) - topInset - 16);
    // Wide screens: between the left panels and the planner, keeping 40 % of the width free
    // (a phone held sideways has no room for both panels' full widths).
    const right = Math.min(PLANNER_PX, Math.round(w * 0.5));
    const left = Math.min(SIDEBAR_PX, Math.max(40, Math.round(w * 0.6) - right));
    map.fitBounds(
      [[Math.min(...lons), Math.min(...lats)], [Math.max(...lons), Math.max(...lats)]],
      {
        padding: phone
          ? { top: topInset + 16, bottom: Math.max(16, bottom), left: 24, right: 24 }
          : { top: 24, bottom: 24, left, right },
        duration: 600,
        maxZoom: 15,
      },
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tripKey, loaded, phone ? bottomInset : 0]);
  // The picked route in PM2.5 colours; the other routes (distinct roads only) thin, in
  // their route colour, tappable.
  const quietShown = tripQuiet && trip?.quiet != null && trip.quiet.same_as == null;
  const picked = trip && !quietShown ? canonical(trip, tripPick) : null;
  const chosenRoute = trip ? (quietShown ? trip.quiet : picked ? trip[picked] : null) : null;
  const pickedRuns = useMemo(
    () => (chosenRoute ? runPaths(chosenRoute.polyline, chosenRoute.runs) : []),
    [chosenRoute],
  );
  // Busy-road stretches of the chosen route (walk / cycle): a red edge under it.
  const busyPaths = useMemo(
    () =>
      chosenRoute && trip?.street_level
        ? (chosenRoute.busy ?? []).map(([a, b]) => ({ path: chosenRoute.polyline.slice(a, b + 1) }))
        : [],
    [chosenRoute, trip?.street_level],
  );
  const otherRoutes = trip
    ? ROUTE_ORDER.filter((k) => canonical(trip, k) === k && k !== picked).map((kind) => ({ kind, path: trip[kind].polyline }))
    : [];
  // Street-scale city surfaces, only when zoomed in on a city.
  const cityImages = useMemo(() => (citySurface ? citySurface.cities.map(cityCanvas) : []), [citySurface]);
  const noEstimateLabels = pickedRuns
    .filter((r) => r.pm25 == null && r.km >= NO_ESTIMATE_LABEL_KM)
    .map((r) => ({ position: r.path[Math.floor(r.path.length / 2)] }));

  // Grey dots first, so coloured dots are drawn on top of them. A new array for every time
  // step makes deck.gl recompute colours and labels.
  const dots = useMemo(() => {
    const base = forecast
      ? stations.map((s) => ({
          station: s,
          aqi: null,
          fc: forecast.stations.find((f) => f.station_id === s.id) ?? null,
        }))
      : makeDots(stations, time, frameAqi);
    return base.sort((a, b) => Number(dotCategory(a) != null) - Number(dotCategory(b) != null));
  }, [stations, time, frameAqi, forecast]);
  const gridArrowsShown = useMemo(() => (wind ? gridArrows(wind, strideFor(zoom)) : []), [wind, zoom]);
  const stationArrows = useMemo(
    () =>
      (wind?.stations ?? []).flatMap((w) => {
        const st = stations.find((s) => s.id === w.station_id);
        return st ? [{ lat: st.lat, lon: st.lon, speed: w.speed, direction: w.direction, name: st.city }] : [];
      }),
    [wind, stations],
  );
  const arrows = useMemo(
    () =>
      (forecast?.stations ?? [])
        .filter((f) => f.wind_to != null && f.wind_speed != null)
        .map((f) => ({ fc: f, station: stations.find((s) => s.id === f.station_id) }))
        .filter((a): a is { fc: StationForecast; station: Station } => a.station != null),
    [forecast, stations],
  );
  const selectedDot = dots.find((d) => d.station.id === selectedId);
  const camsPoints = useMemo(
    () =>
      (cams?.stations ?? []).flatMap((c) => {
        const s = stations.find((x) => x.id === c.station_id);
        return s ? [{ ...c, lat: s.lat, lon: s.lon, name: `${s.city} · ${s.station}` }] : [];
      }),
    [cams, stations],
  );
  // Cluster labels that fit: biggest clusters first, skipping a label that would overlap
  // one already placed (zooming in shows the others). Relative positions depend only on zoom.
  const clusterLabels = useMemo(() => {
    const map = loaded ? mapRef.current : null;
    if (!industries || !map) return [];
    const placed: { x: number; y: number }[] = [];
    return [...industries.clusters]
      .sort((a, b) => b.n_sites - a.n_sites)
      .flatMap((c) => {
        const north = c.outline.reduce((a, b) => (b[1] > a[1] ? b : a))[1];
        const p = map.project([c.lon, north]);
        if (placed.some((q) => Math.abs(q.x - p.x) < 170 && Math.abs(q.y - p.y) < 40)) return [];
        placed.push(p);
        return [{ ...c, north }];
      });
  }, [industries, zoom, loaded]);

  // Industrial sites shown at this zoom (tier 1 always, 2 from zoom 9, 3 from 11).
  const shownSites = useMemo(
    () => (industries ? visibleSites(industries.sites, zoom, renewables) : []),
    [industries, zoom, renewables],
  );

  const tooltip = (info: PickingInfo) => {
    const { object, layer } = info;
    const pixel = (info as PickingInfo & { bitmap?: { pixel: [number, number] } }).bitmap?.pixel;
    if (layer?.id === "pm25-surface" && surface && pixel) {
      const v = valueAt(surface, pixel[0], pixel[1]);
      if (!v) return null;
      const day = surface.heatmap;
      const text =
        `${tr("tip.surface", { v: v.pm25, cat: catName(pm25Name(v.pm25)) })}\n` +
        tr("tip.surfaceDay", { day: formatIST(`${day.date}T06:30:00Z`, "day"), n: day.n_stations }) +
        (v.far ? `\n${tr("tip.far")}` : "");
      return { text, style: TOOLTIP_STYLE };
    }
    if (layer?.id === "cams" && object && cams) {
      const c = object as CamsSet["stations"][number] & { name: string };
      return {
        text: `${c.name}\n${tr("cams.label")}\n` +
          tr("tip.camsValue", { v: Math.round(c.pm25), cat: catName(pm25Name(c.pm25)),
            hour: `${formatIST(cams.time_utc, "dayTime")}–${formatIST(cams.until_utc, "dayTime").slice(-5)} IST` }) +
          (cams.corrected ? `\n${tr("tip.camsRaw", { v: Math.round(c.pm25_raw) })}` : ""),
        style: TOOLTIP_STYLE,
      };
    }
    if (layer?.id === "trip-others" && object && trip) {
      const { kind } = object as { kind: RouteKind };
      const r = trip[kind];
      return {
        text: `${tr("tip.route", { kind: kindName(kind), d: durationText(r.time_minutes), km: Math.round(r.distance_km) })}\n${tr("tip.tap")}`,
        style: TOOLTIP_STYLE,
      };
    }
    if (layer?.id === "trip-runs" && object) {
      const r = object as RunPath;
      const text =
        r.pm25 == null
          ? tr("tip.outside")
          : `${tr("tip.pass", { v: Math.round(r.pm25), cat: catName(pm25Name(r.pm25)) })}\n${r.source === "forecast" ? tr("tip.fromForecast") : tr("tip.fromTypical")}`;
      return { text, style: TOOLTIP_STYLE };
    }
    if (layer?.id === "fires" && object) {
      const f = (object as FireCollection["features"][number]).properties;
      const conf = { l: "low", n: "nominal", h: "high" }[f.confidence] ?? f.confidence;
      return {
        text: `${tr("tip.fire", { src: f.source })}\n${tr("tip.fireDetail", { when: formatIST(f.acq_utc, "dayTime"), frp: f.frp })}\n${tr("tip.fireConf", { c: conf })}${f.in_ap ? "" : tr("tip.outsideAp")}`,
        style: TOOLTIP_STYLE,
      };
    }
    if (layer?.id === "satellite" && object && satellite) {
      const v = (object as SatelliteCollection["features"][number]).properties.value;
      return {
        text: `${satellite.name}\n${v.toLocaleString("en-IN", { maximumSignificantDigits: 3 })} ${satellite.unit} · ${satellite.date} (UTC day)`,
        style: TOOLTIP_STYLE,
      };
    }
    if (layer?.id === "industries" && object) {
      const s = object as IndustrySite;
      const what = tr(`ind.${s.type}` as Key);
      return { text: s.name ? `${s.name}\n${what}` : what, style: TOOLTIP_STYLE };
    }
    if ((layer?.id === "wind-grid" || layer?.id === "wind-stations") && object) {
      const a = object as WindArrow & { name?: string };
      const when = wind?.mode === "forecast" ? tr("tip.forecastSuffix") : wind?.mode === "day" ? tr("tip.dailySuffix") : "";
      return {
        text: `${a.name ? `${a.name}: ` : ""}${tr("tip.windFrom", { dir: compass(a.direction), v: a.speed.toFixed(1) })}${when}`,
        style: TOOLTIP_STYLE,
      };
    }
    if (layer?.id === "wind" && object) {
      const { fc, station } = object as { fc: StationForecast; station: Station };
      const from = COMPASS[Math.round((fc.wind_direction ?? 0) / 45) % 8];
      return { text: `${station.city}: ${tr("tip.windFrom", { dir: from, v: fc.wind_speed!.toFixed(1) })}${tr("tip.forecastSuffix")}`, style: TOOLTIP_STYLE };
    }
    const d = object as Dot | undefined;
    if (!d || layer?.id !== "stations") return null;
    const s = d.station;
    const head = `${s.city} · ${s.station}`;
    let text: string;
    if (forecast) {
      const valid = `${formatIST(forecast.valid_utc, "dayTime")} IST`;
      text = d.fc
        ? `${head}\n${tr("tip.fcValue", { v: Math.round(d.fc.pm25_forecast), cat: catName(d.fc.category) })}\n${tr("tip.fcFor", { when: valid, now: d.fc.pm25_now != null ? Math.round(d.fc.pm25_now) : "–" })}`
        : `${head}\n${tr("tip.noFc")}`;
    } else if (d.aqi != null && time != null) {
      text = `${head}\n${tr("tip.aqi", { aqi: aqiText(d.aqi), cat: catName(categoryOf(d.aqi).name) })}\n${tr("tip.upTo", { when: formatIST(untilOf(time), "dayTime") })}`;
    } else if (d.aqi != null && s.latest) {
      text = `${head}\n${tr("tip.aqi", { aqi: aqiText(d.aqi), cat: catName(categoryOf(d.aqi).name) })}\n${tr("tip.upTo", { when: formatIST(s.latest.until_utc, "dayTime") })}`;
    } else if (time != null) {
      text = `${head}\n${tr("tip.noHour")}`;
    } else {
      text = `${head}\n${tr(s.status === "active" ? "tip.noAqiYet" : "tip.noRecent")}${s.latest ? tr("tip.lastAqi", { day: formatIST(s.latest.until_utc, "day") }) : ""}`;
    }
    return { text, style: TOOLTIP_STYLE };
  };

  const radius = labels ? 15 : 8;
  const layers = [
    // Drawn first, so routes, industries, wind arrows and station dots stay on top. The
    // raster is in lon/lat (equirectangular): deck.gl reprojects it, and the GPU's linear
    // filtering blends neighbouring pixels into a smooth surface.
    new BitmapLayer({
      id: "pm25-surface",
      image: surface?.canvas ?? null,
      bounds: surface
        ? [surface.heatmap.west, surface.heatmap.south, surface.heatmap.east, surface.heatmap.north]
        : [0, 0, 0, 0],
      visible: surface != null,
      _imageCoordinateSystem: COORDINATE_SYSTEM.LNGLAT,
      textureParameters: { minFilter: "linear", magFilter: "linear" },
      pickable: true,
    }),
    // Street-scale city surfaces (Vijayawada), over the state surface, from CITY_ZOOM.
    ...cityImages.map(
      (c, i) =>
        new BitmapLayer({
          id: `city-surface-${i}`,
          image: c.canvas,
          bounds: c.bounds,
          visible: surface != null && zoom >= CITY_ZOOM,
          _imageCoordinateSystem: COORDINATE_SYSTEM.LNGLAT,
          textureParameters: { minFilter: "linear", magFilter: "linear" },
        }),
    ),
    // Satellite columns on the grid cells, see-through, above the PM2.5 surface.
    new GeoJsonLayer({
      id: "satellite",
      data: (satellite ?? { type: "FeatureCollection", features: [] }) as never,
      visible: satellite != null,
      stroked: false,
      filled: true,
      getFillColor: (f: { properties: { value: number } }) =>
        [...satColor(f.properties.value, satellite!.value_p2, satellite!.value_p98), 150] as [number, number, number, number],
      updateTriggers: { getFillColor: [satellite?.date, satellite?.product] },
      pickable: true,
    }),
    // Trip routes, above the surface and under the dots: the other routes thin in their
    // route colour (white casing), then the picked one in the colour of the PM2.5 you pass
    // through (white casing; grey outside AP, where there is no estimate).
    new PathLayer<{ kind: RouteKind; path: [number, number][] }>({
      id: "trip-others-casing",
      data: otherRoutes,
      getPath: (d) => d.path,
      getColor: [255, 255, 255, 230],
      getWidth: 7,
      widthUnits: "pixels",
      capRounded: true,
      jointRounded: true,
    }),
    new PathLayer<{ kind: RouteKind; path: [number, number][] }>({
      id: "trip-others",
      data: otherRoutes,
      getPath: (d) => d.path,
      getColor: (d) => [...rgb(ROUTE_STYLES[d.kind].color), 220] as [number, number, number, number],
      getWidth: 4,
      widthUnits: "pixels",
      capRounded: true,
      jointRounded: true,
      pickable: true,
    }),
    new PathLayer<{ path: [number, number][] }>({
      id: "trip-busy",
      data: busyPaths,
      getPath: (d) => d.path,
      getColor: BUSY_RED,
      getWidth: 17,
      widthUnits: "pixels",
      capRounded: true,
      jointRounded: true,
    }),
    new PathLayer<RunPath>({
      id: "trip-casing",
      data: pickedRuns,
      getPath: (d) => d.path,
      getColor: [255, 255, 255, 240],
      getWidth: 11,
      widthUnits: "pixels",
      capRounded: true,
      jointRounded: true,
    }),
    new PathLayer<RunPath>({
      id: "trip-runs",
      data: pickedRuns,
      getPath: (d) => d.path,
      getColor: (d) => (d.pm25 == null ? NO_ESTIMATE : rampColor(d.pm25)),
      getWidth: 6,
      widthUnits: "pixels",
      capRounded: true,
      jointRounded: true,
      pickable: true,
    }),
    new TextLayer<{ position: [number, number] }>({
      id: "trip-no-estimate",
      data: noEstimateLabels,
      getPosition: (d) => d.position,
      // deck.gl draws glyph by glyph and cannot shape Telugu: a neutral label in Telugu
      // (the hover text explains it in Telugu).
      getText: () => (currentLang() === "te" ? "PM2.5 –" : tr("tip.noEstimate")),
      getSize: 12,
      getColor: [55, 65, 81],
      background: true,
      getBackgroundColor: [255, 255, 255, 230],
      backgroundPadding: [4, 2],
      getPixelOffset: [0, -14],
      fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, sans-serif",
      fontWeight: 600,
    }),
    // Industry clusters: a soft outline under the sites.
    new PolygonLayer<IndustryCluster>({
      id: "industry-clusters",
      data: industries?.clusters ?? [],
      getPolygon: (c) => c.outline as [number, number][],
      getFillColor: (c) => [...hexRgb(CLUSTER_COLOR[c.family]), 28],
      getLineColor: (c) => [...hexRgb(CLUSTER_COLOR[c.family]), 150],
      lineWidthUnits: "pixels",
      getLineWidth: 1.5,
      stroked: true,
      filled: true,
    }),
    // Industrial sites: a white outline (the same shape, larger), then the type's colour;
    // the open site gets a dark outline. Under the station dots.
    new IconLayer<IndustrySite>({
      id: "industries-halo",
      data: shownSites,
      getPosition: (s) => [s.lon, s.lat],
      getIcon: (s) => TYPE_ICONS[s.type],
      sizeUnits: "pixels",
      getSize: (s) => siteSize(s) + (s.osm_id === industryId ? 10 : 6),
      getColor: (s) => (s.osm_id === industryId ? [...OUTLINE, 255] : [255, 255, 255, 240]),
      updateTriggers: { getSize: industryId, getColor: industryId },
    }),
    new IconLayer<IndustrySite>({
      id: "industries",
      data: shownSites,
      getPosition: (s) => [s.lon, s.lat],
      getIcon: (s) => TYPE_ICONS[s.type],
      sizeUnits: "pixels",
      getSize: siteSize,
      getColor: (s) => [...hexRgb(TYPE_STYLE[s.type].color), 255],
      pickable: true,
    }),
    // Fires: red circles, area ~ radiative power; under the wind arrows and station dots.
    new ScatterplotLayer<FireCollection["features"][number]>({
      id: "fires",
      data: fires?.features ?? [],
      getPosition: (f) => f.geometry.coordinates,
      radiusUnits: "pixels",
      getRadius: (f) => fireRadius(f.properties.frp),
      getFillColor: (f) => [220, 38, 38, f.properties.confidence === "l" ? 120 : 210],
      getLineColor: [127, 29, 29, 230],
      stroked: true,
      lineWidthUnits: "pixels",
      getLineWidth: 1,
      pickable: true,
    }),
    // Wind vectors: small arrows on the grid (thinned by zoom), large ones beside the
    // stations; they point where the air goes (downwind), darker = stronger. A white
    // halo (the same arrow, larger) keeps them visible on any colour.
    ...[
      { id: "wind-grid", data: gridArrowsShown, size: gridArrowSize, offset: false },
      { id: "wind-stations", data: stationArrows, size: stationArrowSize, offset: true },
    ].flatMap(({ id, data, size, offset }) => {
      const angle = (a: WindArrow) => -((a.direction + 180) % 360);
      const pixelOffset = (a: WindArrow): [number, number] => {
        if (!offset) return [0, 0];
        const r = radius + size(a) / 2 + 2;
        const b = (((a.direction + 180) % 360) * Math.PI) / 180;
        return [r * Math.sin(b), -r * Math.cos(b)];
      };
      const common = {
        data,
        getPosition: (a: WindArrow) => [a.lon, a.lat] as [number, number],
        getIcon: () => ARROW_ICON,
        sizeUnits: "pixels" as const,
        getAngle: angle,
        getPixelOffset: pixelOffset,
        updateTriggers: { getPixelOffset: radius },
        visible: wind != null,
      };
      return [
        new IconLayer<WindArrow>({ ...common, id: `${id}-halo`, getSize: (a) => size(a) + 5, getColor: [255, 255, 255, 220] }),
        new IconLayer<WindArrow>({ ...common, id, getSize: size, getColor: (a) => [...windColor(a.speed), 255], pickable: true }),
      ];
    }),
    // Forecast view without wind vectors: an arrow beside each station, pointing where the wind blows.
    new IconLayer<{ fc: StationForecast; station: Station }>({
      id: "wind",
      data: wind ? [] : arrows,
      getPosition: (a) => [a.station.lon, a.station.lat],
      getIcon: () => ARROW_ICON,
      sizeUnits: "pixels",
      getSize: (a) => arrowSize(a.fc.wind_speed!),
      getAngle: (a) => -a.fc.wind_to!,
      getPixelOffset: (a) => {
        const r = radius + arrowSize(a.fc.wind_speed!) / 2 + 2;
        const b = (a.fc.wind_to! * Math.PI) / 180;
        return [r * Math.sin(b), -r * Math.cos(b)];
      },
      getColor: (a) => [...ARROW_INK, arrowAlpha(a.fc.wind_speed!)],
      updateTriggers: { getPixelOffset: radius },
      pickable: true,
    }),
    // CAMS model values beside the stations (feed older than 3 h): a dark-outlined diamond in
    // the surface's PM2.5 colours, up and right of the station dot.
    ...[
      { id: "cams-halo", size: 19, color: () => [...OUTLINE, 235] as [number, number, number, number] },
      { id: "cams", size: 14, color: (c: { pm25: number }) => [...rampColor(c.pm25), 255] as [number, number, number, number] },
    ].map(({ id, size, color }) =>
      new IconLayer<CamsSet["stations"][number] & { lat: number; lon: number; name: string }>({
        id,
        data: camsPoints,
        getPosition: (c) => [c.lon, c.lat],
        getIcon: () => DIAMOND_ICON,
        sizeUnits: "pixels",
        getSize: size,
        getColor: color,
        getPixelOffset: [radius + 7, -(radius + 7)],
        updateTriggers: { getPixelOffset: radius },
        pickable: id === "cams",
      }),
    ),
    new ScatterplotLayer<Dot>({
      id: "stations",
      data: dots,
      getPosition: (d) => [d.station.lon, d.station.lat],
      radiusUnits: "pixels",
      getRadius: radius,
      getFillColor: (d) => rgb((dotCategory(d) ?? NO_DATA).color),
      stroked: true,
      lineWidthUnits: "pixels",
      getLineWidth: 1.5,
      getLineColor: (d) => (dotCategory(d) ? OUTLINE : rgb(NO_DATA.line)),
      pickable: true,
    }),
    new ScatterplotLayer<Dot>({
      id: "selected-ring",
      data: selectedDot ? [selectedDot] : [],
      getPosition: (d) => [d.station.lon, d.station.lat],
      radiusUnits: "pixels",
      getRadius: radius + 4,
      filled: false,
      stroked: true,
      lineWidthUnits: "pixels",
      getLineWidth: 3,
      getLineColor: OUTLINE,
    }),
    new TextLayer<Dot>({
      id: "station-aqi",
      data: labels ? dots.filter((d) => dotCategory(d) != null) : [],
      getPosition: (d) => [d.station.lon, d.station.lat],
      getText: dotText,
      getColor: (d) => rgb(dotCategory(d)!.ink),
      getSize: 12,
      fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, sans-serif",
      fontWeight: 700,
      characterSet: "0123456789+",
      getTextAnchor: "middle",
      getAlignmentBaseline: "center",
    }),
  ];

  return (
    <MapLibre
      ref={mapRef}
      mapLib={maplibregl}
      initialViewState={{ bounds: AP_BOUNDS, fitBoundsOptions: { padding: 16 } }}
      mapStyle={BASEMAP_STYLE}
      style={{ width: "100%", height: "100%" }}
      dragRotate={false}
      touchPitch={false}
      onLoad={(e) => {
        setHeight(e.target.getContainer().clientHeight);
        setLoaded(true);
        // Development only: lets the browser checks (scripts/*.mjs) move the map.
        if (import.meta.env.DEV) (window as unknown as { __airqMap?: maplibregl.Map }).__airqMap = e.target;
      }}
      onResize={(e) => setHeight(e.target.getContainer().clientHeight)}
      onMoveStart={(e) => {
        if (e.originalEvent) {
          userMoved.current = true;
          movedSinceFit.current = true;
        }
      }}
      onMoveEnd={(e) => {
        const { latitude, longitude, zoom: z } = e.viewState;
        onView?.({ lat: latitude, lon: longitude, zoom: z });
      }}
      onZoom={(e) => {
        setLabels(e.viewState.zoom >= LABEL_ZOOM);
        setZoom(e.viewState.zoom);
      }}
    >
      {/* Bottom right: the route planner takes the top right of wide screens. */}
      {!phone && <NavigationControl position="bottom-right" showCompass={false} />}
      <DeckOverlay
        layers={layers}
        getTooltip={tooltip}
        pickingRadius={10}
        onClick={(info) => {
          if (info.layer?.id === "trip-others" && info.object) {
            onTripPick((info.object as { kind: RouteKind }).kind);
            return;
          }
          const station = info.layer?.id === "stations" ? (info.object as Dot | undefined)?.station : undefined;
          const site = info.layer?.id === "industries" ? (info.object as IndustrySite | undefined) : undefined;
          if (onMapTap) {
            if (Date.now() - pinPressed.current < 800) return; // the tap was on a pin
            // Planner open: the tap (or the station) is offered as a place of the trip.
            const [lon, lat] = station ? [station.lon, station.lat] : (info.coordinate ?? []);
            if (lat != null && lon != null)
              onMapTap({ lat, lon, label: station ? stationLabel(station) : undefined, stationId: station?.id });
            return;
          }
          onSelect(station?.id ?? null);
          onIndustry?.(station ? null : (site ?? null));
        }}
      />
      {/* Cluster labels as HTML, so Telugu text is shaped by the browser; a tap zooms in. */}
      {clusterLabels.map((c) => {
        return (
          <Marker key={c.cluster_id} longitude={c.lon} latitude={c.north} anchor="bottom" style={{ zIndex: 4 }}>
            <button
              type="button"
              title={tr("ind.cluster.zoom")}
              onClick={(e) => {
                e.stopPropagation();
                mapRef.current?.fitBounds(clusterBounds(c), { padding: 60, maxZoom: 12, duration: 800 });
              }}
              className="max-w-44 rounded-md bg-white/90 px-1.5 py-0.5 text-center text-[11px] font-semibold leading-tight shadow-sm"
              style={{ color: CLUSTER_COLOR[c.family] }}
            >
              {tr(`ind.cluster.${c.family}` as Key, { town: c.town })}
              <span className="block font-normal text-neutral-600">{tr("ind.cluster.sites", { n: c.n_sites })}</span>
            </button>
          </Marker>
        );
      })}
      {tripPlaces?.map((p, i) =>
        isSet(p) ? (
          <Marker
            key={p.key}
            longitude={p.lon!}
            latitude={p.lat!}
            anchor="center"
            draggable
            onDragStart={() => (pinDragged.current = Date.now())}
            onDragEnd={(e) => {
              pinDragged.current = pinPressed.current = Date.now();
              onPlaceMove(i, e.lngLat.lat, e.lngLat.lng);
            }}
            onClick={(e) => {
              e.originalEvent.stopPropagation();
              // A drag ends with a click on some browsers: only a real tap removes the pin.
              if (Date.now() - pinDragged.current > 400) onPlaceRemove(i);
            }}
            style={{ zIndex: 5 }} // above deck.gl's canvas (station dots)
          >
            <span role="button" tabIndex={0} aria-label={tr("routes.pinAria", { role: placeRole(i, tripPlaces.length), place: p.label })}
              title={tr("routes.pinAria", { role: placeRole(i, tripPlaces.length), place: p.label })}
              onPointerDown={() => (pinPressed.current = Date.now())}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === "Delete" || e.key === "Backspace") onPlaceRemove(i);
              }}
              className="block cursor-grab touch-none">
              <PinBadge text={placeBadge(i, tripPlaces.length)} size={30} />
            </span>
          </Marker>
        ) : null,
      )}
    </MapLibre>
  );
}
