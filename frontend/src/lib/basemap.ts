// Basemap: OpenFreeMap "Positron" (light grey, so AQI colours stand out).
// Terms checked 9 Oct 2026 (https://openfreemap.org, /tos): free, no API key, no limit on
// map views, commercial use allowed. Attribution is required; it comes with the tiles
// ("OpenFreeMap © OpenMapTiles Data from OpenStreetMap") and MapLibre shows it.
// No uptime guarantee: if it goes away, self-host a Protomaps file and change this URL.
export const BASEMAP_STYLE = "https://tiles.openfreemap.org/styles/positron";

export type Bounds = [[number, number], [number, number]];

// Andhra Pradesh: [west, south], [east, north] in degrees (longitude, latitude).
export const AP_BOUNDS: Bounds = [
  [76.7, 12.6],
  [84.8, 19.2],
];

/** Phone-sized screen (Tailwind's `sm` breakpoint is 640px). */
export function isPhone(): boolean {
  return window.matchMedia("(max-width: 639px)").matches;
}

/** Low screen, e.g. a phone held sideways: the header must stay small. */
export function isShort(): boolean {
  return window.matchMedia("(max-height: 500px)").matches;
}

/** Box around the given points plus a margin in degrees (used to frame phones on stations). */
export function pointsBounds(points: { lat: number; lon: number }[], margin = 0.2): Bounds {
  const lons = points.map((p) => p.lon);
  const lats = points.map((p) => p.lat);
  return [
    [Math.min(...lons) - margin, Math.min(...lats) - margin],
    [Math.max(...lons) + margin, Math.max(...lats) + margin],
  ];
}
