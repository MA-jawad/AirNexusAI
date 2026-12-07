// Route planner (v2): its state, how it is kept in the URL (a link restores the trip), and
// small helpers for plain-language text and the Google Maps link.

import type { RouteKind, Station, TripMode, TripRoute } from "../api/types";
import { currentLang, tr } from "../i18n";
import { durationText } from "./routes";

export const MAX_STOPS = 5;
const IST_MS = 5.5 * 3_600_000;

/** One place of the trip (from, a stop, to); lat/lon null until chosen. */
export interface TripPlace {
  key: string; // stable React key
  lat: number | null;
  lon: number | null;
  label: string;
  /** A station picked as the place; kept as its id in links (as the first planner did). */
  stationId?: number;
}

export interface TripState {
  open: boolean;
  places: TripPlace[]; // from, stops..., to (always at least two entries)
  mode: TripMode;
  lambda: number;
  /** Departure, ISO UTC; null = now. */
  depart: string | null;
  pick: RouteKind;
}

let counter = 0;
export const newKey = (): string => `place-${counter++}`;
export const emptyPlace = (): TripPlace => ({ key: newKey(), lat: null, lon: null, label: "" });
export const isSet = (p: TripPlace): boolean => p.lat != null && p.lon != null;

export const TRIP_MODES: { mode: TripMode; label: string; long: string; google: string }[] = [
  { mode: "car", label: "Car (AC)", long: "a car with AC on recirculation, windows closed", google: "driving" },
  { mode: "two_wheeler", label: "Two-wheeler", long: "a two-wheeler", google: "two-wheeler" },
  { mode: "bus", label: "Bus", long: "a bus", google: "transit" },
  { mode: "cycle", label: "Cycle", long: "a cycle", google: "bicycling" },
  { mode: "walk", label: "Walk", long: "walking", google: "walking" },
];
export const modeInfo = (m: TripMode) => {
  const info = TRIP_MODES.find((x) => x.mode === m)!;
  return { ...info, label: tr(`mode.${m}`), long: tr(`mode.long.${m}`) };
};

export function stationLabel(s: Station): string {
  return `${s.city} · ${s.station}`;
}

/** "From", "Stop 2", "To" for the place at index i of n. */
export function placeRole(i: number, n: number): string {
  return i === 0 ? tr("routes.from") : i === n - 1 ? tr("routes.to") : tr("routes.stop", { n: i });
}

/** Map pin letter: A for the start, B for the end, 1-5 for stops. */
export function placeBadge(i: number, n: number): string {
  return i === 0 ? "A" : i === n - 1 ? "B" : String(i);
}

// ---------------------------------------------------------------- URL
// New links: ?route=1&from=16.50620,80.64800&fromName=Vijayawada
//   &stop=17.00050,81.80400,Rajamahendravaram (repeated, in order)&to=..&toName=..
//   &mode=car|two_wheeler|bus|cycle|walk&lambda=0.5&depart=2026-10-17T03:30:00.000Z&pick=balanced
// Old links of the station planner still open: ?route=1&from=3409493&to=5628&mode=car&lambda=0.7
// (station ids; mode bike = cycle).

const URL_KEYS = ["route", "from", "fromName", "to", "toName", "stop", "mode", "lambda", "depart", "pick"];

function coords(text: string): [number, number] | null {
  const [a, b] = text.split(",").map(Number);
  return Number.isFinite(a) && Number.isFinite(b) && Math.abs(a) <= 90 && Math.abs(b) <= 180 ? [a, b] : null;
}

function placeFromParam(value: string | null, name: string | null): TripPlace {
  const place = emptyPlace();
  if (!value) return place;
  if (/^\d+$/.test(value)) return { ...place, stationId: Number(value), label: name ?? "" };
  const c = coords(value);
  return c ? { ...place, lat: c[0], lon: c[1], label: name || `${c[0].toFixed(4)}, ${c[1].toFixed(4)}` } : place;
}

function stopFromParam(value: string): TripPlace | null {
  const [lat, lon, ...rest] = value.split(",");
  const c = coords(`${lat},${lon}`);
  if (!c) return null;
  return { ...emptyPlace(), lat: c[0], lon: c[1], label: rest.join(",") || `${c[0].toFixed(4)}, ${c[1].toFixed(4)}` };
}

export function tripFromUrl(): TripState {
  const q = new URLSearchParams(window.location.search);
  const modeParam = q.get("mode");
  const mode: TripMode =
    modeParam === "bike" ? "cycle" : TRIP_MODES.some((m) => m.mode === modeParam) ? (modeParam as TripMode) : "car";
  const lambda = Number(q.get("lambda"));
  const depart = q.get("depart");
  const pick = q.get("pick");
  const stops = q.getAll("stop").map(stopFromParam).filter((p): p is TripPlace => p != null).slice(0, MAX_STOPS);
  return {
    open: q.get("route") === "1",
    places: [placeFromParam(q.get("from"), q.get("fromName")), ...stops, placeFromParam(q.get("to"), q.get("toName"))],
    mode,
    lambda: q.has("lambda") && lambda >= 0 && lambda <= 1 ? lambda : 0.5,
    depart: depart && Number.isFinite(Date.parse(depart)) && Date.parse(depart) > Date.now() ? depart : null,
    pick: pick === "fastest" || pick === "cleanest" ? pick : "balanced",
  };
}

const fixed = (p: TripPlace) => `${p.lat!.toFixed(5)},${p.lon!.toFixed(5)}`;

export function writeTripToUrl(url: URL, s: TripState): void {
  for (const k of URL_KEYS) url.searchParams.delete(k);
  if (!s.open) return;
  url.searchParams.set("route", "1");
  const n = s.places.length;
  s.places.forEach((p, i) => {
    if (!isSet(p) && p.stationId == null) return;
    if (i === 0 || i === n - 1) {
      const key = i === 0 ? "from" : "to";
      if (p.stationId != null) url.searchParams.set(key, String(p.stationId));
      else {
        url.searchParams.set(key, fixed(p));
        if (p.label) url.searchParams.set(`${key}Name`, p.label);
      }
    } else if (isSet(p)) {
      url.searchParams.append("stop", `${fixed(p)}${p.label ? `,${p.label}` : ""}`);
    }
  });
  url.searchParams.set("mode", s.mode);
  url.searchParams.set("lambda", String(s.lambda));
  if (s.depart) url.searchParams.set("depart", s.depart);
  url.searchParams.set("pick", s.pick);
}

/** Places given as station ids (old links): their position and name, once stations load. */
export function withStations(s: TripState, stations: Station[]): TripState {
  if (!s.places.some((p) => p.stationId != null && !isSet(p))) return s;
  return {
    ...s,
    places: s.places.map((p) => {
      if (p.stationId == null || isSet(p)) return p;
      const st = stations.find((x) => x.id === p.stationId);
      return st ? { ...p, lat: st.lat, lon: st.lon, label: p.label || stationLabel(st) } : p;
    }),
  };
}

// ---------------------------------------------------------------- text

/** "12 min longer, 18 % less pollution" compared with the fastest route. */
export function comparedText(r: TripRoute, fastest: TripRoute): string {
  const dt = r.time_minutes - fastest.time_minutes;
  const d = durationText(Math.abs(dt));
  const time = Math.abs(dt) < 1 ? tr("routes.aboutAsFast") : tr(dt > 0 ? "routes.longer" : "routes.shorter", { d });
  const pct = fastest.exposure > 0 ? 100 * (1 - r.exposure / fastest.exposure) : 0;
  const p = Math.round(Math.abs(pct));
  const air = Math.abs(pct) < 1 ? tr("routes.sameAir") : tr(pct > 0 ? "routes.lessAir" : "routes.moreAir", { p });
  return `${time}, ${air}`;
}

/** IST clock time "16:22" of an ISO time. */
export function clockIST(iso: string): string {
  return new Date(Date.parse(iso) + IST_MS).toISOString().slice(11, 16);
}

/** "today 16:22", "tomorrow 07:30" or "19 Oct 07:30" (IST). */
export function whenIST(iso: string, now = Date.now()): string {
  const day = (t: number) => Math.floor((t + IST_MS) / 86_400_000);
  const d = day(Date.parse(iso)) - day(now);
  const date = new Date(Date.parse(iso) + IST_MS);
  const prefix =
    d === 0
      ? tr("time.today")
      : d === 1
        ? tr("time.tomorrow")
        : date.toLocaleDateString(currentLang() === "te" ? "te-IN" : "en-IN", { day: "numeric", month: "short", timeZone: "UTC" });
  return `${prefix} ${clockIST(iso)}`;
}

/** <input type="datetime-local"> value in IST ("2026-10-17T15:30") from an ISO time. */
export function toIstInput(iso: string): string {
  return new Date(Date.parse(iso) + IST_MS).toISOString().slice(0, 16);
}

/** ISO UTC from an IST datetime-local value. */
export function fromIstInput(value: string): string {
  return new Date(Date.parse(`${value}:00Z`) - IST_MS).toISOString();
}

// ---------------------------------------------------------------- Google Maps

/** Public Google Maps directions link (no API key), through our stops and the shaping
 *  points that keep Google on the same roads. Buses: Google's transit directions, which
 *  ignore waypoints, so none are sent. */
export function googleMapsUrl(places: TripPlace[], route: TripRoute, mode: TripMode): string {
  const set = places.filter(isSet);
  const from = set[0];
  const to = set[set.length - 1];
  const url = new URL("https://www.google.com/maps/dir/");
  url.searchParams.set("api", "1");
  url.searchParams.set("origin", fixed(from));
  url.searchParams.set("destination", fixed(to));
  url.searchParams.set("travelmode", modeInfo(mode).google);
  if (mode !== "bus" && route.google_waypoints.length) {
    url.searchParams.set("waypoints", route.google_waypoints.map(([la, lo]) => `${la},${lo}`).join("|"));
  }
  return url.toString();
}
