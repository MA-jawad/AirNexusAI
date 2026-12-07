// Wind vectors: colours by speed, compass names, and which grid points to draw at a zoom.
import type { WindField } from "../api/types";
import type { RGB } from "./aqi";

export const COMPASS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
export function compass(directionFrom: number): string {
  return COMPASS[Math.round(directionFrom / 45) % 8];
}

// Light = calm, dark = strong (one hue, slate). 6 m/s and above is the darkest.
export const WIND_RAMP: [number, RGB][] = [
  [0, [148, 163, 184]],
  [2, [100, 116, 139]],
  [4, [51, 65, 85]],
  [6, [15, 23, 42]],
];
export const WIND_MAX = 6;

export function windColor(speed: number): RGB {
  const v = Math.max(0, Math.min(WIND_MAX, speed));
  for (let i = 1; i < WIND_RAMP.length; i++) {
    const [b, cb] = WIND_RAMP[i];
    if (v <= b) {
      const [a, ca] = WIND_RAMP[i - 1];
      const t = (v - a) / (b - a);
      return [0, 1, 2].map((k) => Math.round(ca[k] + t * (cb[k] - ca[k]))) as RGB;
    }
  }
  return WIND_RAMP[WIND_RAMP.length - 1][1];
}

export function windRampCss(): string {
  return `linear-gradient(to right, ${WIND_RAMP.map(([v, c]) => `rgb(${c.join(",")}) ${(100 * v) / WIND_MAX}%`).join(", ")})`;
}

export interface WindArrow {
  lat: number;
  lon: number;
  speed: number;
  direction: number;
}

/** Grid points to draw: about every 50 km over the whole state, denser when zoomed in. */
export function strideFor(zoom: number): number {
  if (zoom < 7.5) return 10; // 0.5°, ~55 km
  if (zoom < 9) return 4; // 0.2°, ~22 km
  return 2; // 0.1°, ~11 km
}

export function gridArrows(w: WindField, stride: number): WindArrow[] {
  if (!w.lat.length) return [];
  const north = Math.max(...w.lat);
  const west = Math.min(...w.lon);
  const out: WindArrow[] = [];
  for (let i = 0; i < w.lat.length; i++) {
    const r = Math.round((north - w.lat[i]) / w.step_deg);
    const c = Math.round((w.lon[i] - west) / w.step_deg);
    if (r % stride === stride >> 1 && c % stride === stride >> 1)
      out.push({ lat: w.lat[i], lon: w.lon[i], speed: w.speed[i], direction: w.direction[i] });
  }
  return out;
}

// Wind arrow (points up = north before rotation); a mask icon, so deck.gl colours it.
export const ARROW_ICON = {
  url:
    "data:image/svg+xml;charset=utf-8," +
    encodeURIComponent(
      '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><path d="M32 3 L54 31 L39 31 L39 61 L25 61 L25 31 L10 31 Z" fill="#fff"/></svg>',
    ),
  width: 64,
  height: 64,
  mask: true,
};

/** u (east) and v (north) in m/s from speed and the direction the wind comes FROM. */
export function toUV(speed: number, directionFrom: number): [number, number] {
  const r = (directionFrom * Math.PI) / 180;
  return [-speed * Math.sin(r), -speed * Math.cos(r)];
}

/** Nearest-point lookup of u, v on the wind grid (null outside AP). */
export function windLookup(w: WindField): (lon: number, lat: number) => [number, number] | null {
  if (!w.lat.length) return () => null;
  const north = Math.max(...w.lat);
  const west = Math.min(...w.lon);
  const step = w.step_deg;
  const index = new Map<number, number>();
  for (let i = 0; i < w.lat.length; i++) {
    const r = Math.round((north - w.lat[i]) / step);
    const c = Math.round((w.lon[i] - west) / step);
    index.set(r * 100_000 + c, i);
  }
  return (lon, lat) => {
    const i = index.get(Math.round((north - lat) / step) * 100_000 + Math.round((lon - west) / step));
    return i == null ? null : toUV(w.speed[i], w.direction[i]);
  };
}
