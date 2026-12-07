// School trip (docs/routing_city.md): Home and School saved on this device, and departure
// times around school hours.

import { emptyPlace, type TripPlace } from "./trip";

const STORE = "airq.schoolTrip";
const IST_MS = 5.5 * 3_600_000;

export interface SavedPlace {
  lat: number;
  lon: number;
  label: string;
}
export interface SchoolPlaces {
  home: SavedPlace | null;
  school: SavedPlace | null;
}

/** Morning and afternoon departures offered as buttons (IST). */
export const SCHOOL_TIMES = ["07:30", "08:00", "08:30", "13:00", "14:00", "15:00", "16:00"];

export function loadSchool(): SchoolPlaces {
  try {
    const v = JSON.parse(localStorage.getItem(STORE) ?? "null");
    return { home: v?.home ?? null, school: v?.school ?? null };
  } catch {
    return { home: null, school: null };
  }
}

export function saveSchool(p: SchoolPlaces): void {
  try {
    localStorage.setItem(STORE, JSON.stringify(p));
  } catch {
    // storage blocked: kept for this visit only
  }
}

export function toSaved(p: TripPlace): SavedPlace | null {
  return p.lat != null && p.lon != null ? { lat: p.lat, lon: p.lon, label: p.label } : null;
}

export function toPlace(s: SavedPlace): TripPlace {
  return { ...emptyPlace(), lat: s.lat, lon: s.lon, label: s.label };
}

/** ISO time of the next `hh:mm` IST (today if still ahead, else tomorrow). */
export function nextIST(hhmm: string, now = Date.now()): string {
  const [h, m] = hhmm.split(":").map(Number);
  const local = new Date(now + IST_MS);
  const target = Date.UTC(local.getUTCFullYear(), local.getUTCMonth(), local.getUTCDate(), h, m) - IST_MS;
  return new Date(target > now + 60_000 ? target : target + 86_400_000).toISOString();
}

/** The `hh:mm` IST of an ISO time. */
export function hhmmIST(iso: string): string {
  return new Date(Date.parse(iso) + IST_MS).toISOString().slice(11, 16);
}
