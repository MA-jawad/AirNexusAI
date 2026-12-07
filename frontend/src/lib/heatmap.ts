// The smooth PM2.5 surface (GET /grid/heatmap): decoding and colouring.
// The ramp runs blue -> yellow -> red with its stops at CPCB's PM2.5 breakpoints
// (24-h, µg/m³: 30 Good, 60 Satisfactory, 90 Moderate, 120 Poor, 250 Very Poor), so the
// colours still read as the AQI categories while varying smoothly between them.

import type { CitySurface, Heatmap } from "../api/types";
import type { RGB } from "./aqi";

export const RAMP: [number, RGB][] = [
  [0, [49, 104, 178]], // blue
  [30, [116, 173, 209]], // light blue
  [60, [254, 224, 104]], // yellow
  [90, [253, 141, 60]], // orange
  [120, [215, 48, 39]], // red
  [250, [103, 0, 13]], // dark red
];
export const RAMP_MAX = 250;
const ALPHA = 175;
const ALPHA_FAR = 80;

export function rampColor(pm25: number): RGB {
  const v = Math.max(0, Math.min(RAMP_MAX, pm25));
  for (let i = 1; i < RAMP.length; i++) {
    const [b, cb] = RAMP[i];
    if (v <= b) {
      const [a, ca] = RAMP[i - 1];
      const t = (v - a) / (b - a);
      return [0, 1, 2].map((k) => Math.round(ca[k] + t * (cb[k] - ca[k]))) as RGB;
    }
  }
  return RAMP[RAMP.length - 1][1];
}

/** CSS gradient of the ramp over 0..max µg/m³ (for the legend). */
export function rampCss(max = 150): string {
  const stops = RAMP.filter(([v]) => v <= max).map(([v, c]) => `rgb(${c.join(",")}) ${(100 * v) / max}%`);
  return `linear-gradient(to right, ${stops.join(", ")}, rgb(${rampColor(max).join(",")}) 100%)`;
}

export const PM25_NAMES: [number, string][] = [
  [30, "Good"], [60, "Satisfactory"], [90, "Moderate"], [120, "Poor"], [250, "Very Poor"], [Infinity, "Severe"],
];
export function pm25Name(pm25: number): string {
  return PM25_NAMES.find(([max]) => Math.round(pm25) <= max)![1];
}

export function decode(b64: string): Uint8Array {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

export interface Surface {
  heatmap: Heatmap;
  canvas: HTMLCanvasElement;
  pm25: Uint8Array; // 0 outside AP, else 1 + PM2.5
  far: Uint8Array;
}

/** The coloured image (one pixel per raster cell; the GPU smooths it when drawing). */
export function surfaceOf(h: Heatmap): Surface {
  const pm25 = decode(h.pm25);
  const far = decode(h.far);
  const canvas = document.createElement("canvas");
  canvas.width = h.width;
  canvas.height = h.height;
  const ctx = canvas.getContext("2d")!;
  const img = ctx.createImageData(h.width, h.height);
  for (let i = 0; i < pm25.length; i++) {
    if (pm25[i] === 0) continue;
    const c = rampColor(pm25[i] - 1);
    img.data.set([c[0], c[1], c[2], far[i] ? ALPHA_FAR : ALPHA], 4 * i);
  }
  ctx.putImageData(img, 0, 0);
  return { heatmap: h, canvas, pm25, far };
}

/** PM2.5 at a pixel of the surface, or null outside AP. */
export function valueAt(s: Surface, x: number, y: number): { pm25: number; far: boolean } | null {
  const { width, height } = s.heatmap;
  const i = Math.min(height - 1, Math.max(0, Math.floor(y))) * width + Math.min(width - 1, Math.max(0, Math.floor(x)));
  return s.pm25[i] ? { pm25: s.pm25[i] - 1, far: s.far[i] === 1 } : null;
}

/** A city's street-scale surface as an image (row 0 of the data is the south edge). */
export function cityCanvas(c: CitySurface): { canvas: HTMLCanvasElement; bounds: [number, number, number, number] } {
  const canvas = document.createElement("canvas");
  canvas.width = c.nx;
  canvas.height = c.ny;
  const ctx = canvas.getContext("2d")!;
  const img = ctx.createImageData(c.nx, c.ny);
  for (let r = 0; r < c.ny; r++) {
    for (let k = 0; k < c.nx; k++) {
      const v = c.values[r * c.nx + k];
      if (v == null) continue;
      const col = rampColor(v);
      img.data.set([col[0], col[1], col[2], ALPHA], 4 * ((c.ny - 1 - r) * c.nx + k));
    }
  }
  ctx.putImageData(img, 0, 0);
  return { canvas, bounds: [c.lon0, c.lat0, c.lon0 + c.nx * c.step, c.lat0 + c.ny * c.step] };
}
