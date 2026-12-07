// Satellite layers: one sequential hue (light -> dark purple) for the columns, red for fires.
import type { SatelliteProduct } from "../api/types";
import type { RGB } from "./aqi";

export const PRODUCTS: { key: SatelliteProduct; label: string }[] = [
  { key: "no2", label: "NO₂ (Sentinel-5P)" },
  { key: "so2", label: "SO₂ (Sentinel-5P)" },
  { key: "co", label: "CO (Sentinel-5P)" },
  { key: "aod", label: "AOD (MODIS)" },
];

const LOW: RGB = [239, 237, 245];
const HIGH: RGB = [63, 0, 125];

/** Colour of a value between the day's 2nd and 98th percentiles. */
export function satColor(value: number, lo: number, hi: number): RGB {
  const t = hi > lo ? Math.max(0, Math.min(1, (value - lo) / (hi - lo))) : 0.5;
  return [0, 1, 2].map((k) => Math.round(LOW[k] + t * (HIGH[k] - LOW[k]))) as RGB;
}
export const SAT_RAMP_CSS = `linear-gradient(to right, rgb(${LOW.join(",")}), rgb(${HIGH.join(",")}))`;

/** Marker radius (px) of a fire from its radiative power (MW): area grows with FRP. */
export function fireRadius(frp: number): number {
  return Math.min(2 + 1.2 * Math.sqrt(Math.max(frp, 0)), 12);
}
