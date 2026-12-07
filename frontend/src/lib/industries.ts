// Industry layer (docs/industries.md): one icon shape and colour per type, which tiers
// show at which zoom, and how big tier-1 sites are drawn.

import type { IndustryCluster, IndustrySite, IndustryType } from "../api/types";

/** 64 x 64 silhouettes, drawn as masks (map) or plain SVG paths (legend, card). */
export const TYPE_STYLE: Record<IndustryType, { path: string; color: string }> = {
  // cooling tower
  coal_power: { path: "M14 60 C22 44 22 26 15 6 H49 C42 26 42 44 50 60 Z", color: "#3f3f46" },
  // flame
  gas_power: { path: "M32 3 C38 16 52 24 52 41 A20 20 0 0 1 12 41 C12 31 18 25 22 18 C25 26 28 28 30 30 C33 22 34 12 32 3 Z", color: "#ea580c" },
  // lightning bolt
  other_power: { path: "M36 2 L10 36 H28 L22 62 L54 24 H35 Z", color: "#a16207" },
  // I-beam
  steel: { path: "M6 6 H58 V18 H39 V46 H58 V58 H6 V46 H25 V18 H6 Z", color: "#1d4ed8" },
  // silo with a cone
  cement: { path: "M18 60 V24 L32 6 L46 24 V60 Z", color: "#78716c" },
  // column and tank
  refinery: { path: "M10 60 V8 H24 V60 Z M30 60 V36 C30 28 56 28 56 36 V60 Z", color: "#b91c1c" },
  // sprout
  fertilizer: { path: "M29 60 V36 C14 36 6 26 6 10 C20 10 29 18 30 30 C31 16 42 6 58 6 C58 24 48 34 35 34 V60 Z", color: "#15803d" },
  // flask
  chemical_pharma: { path: "M23 4 H41 V22 L59 56 C60 59 58 61 55 61 H9 C6 61 4 59 5 56 L23 22 Z", color: "#7e22ce" },
  // ingot
  metal_alloy: { path: "M2 52 L14 22 H50 L62 52 Z", color: "#0f766e" },
  // anchor
  port: { path: "M29 4 H35 V14 H45 V20 H35 V50 C43 49 49 44 51 36 L58 40 C55 52 45 60 32 60 C19 60 9 52 6 40 L13 36 C15 44 21 49 29 50 V20 H19 V14 H29 Z", color: "#0369a1" },
  // bricks
  brick_kiln: { path: "M2 40 H30 V60 H2 Z M34 40 H62 V60 H34 Z M16 16 H48 V36 H16 Z", color: "#c2410c" },
  // factory roofline
  industrial_estate: { path: "M4 60 V30 L18 38 V30 L32 38 V30 L46 38 V8 H58 V60 Z", color: "#475569" },
  // drop
  wastewater: { path: "M32 4 C32 4 10 32 10 44 A22 22 0 0 0 54 44 C54 32 32 4 32 4 Z", color: "#0891b2" },
  // square with a notch (a generic works)
  other_industry: { path: "M8 20 H24 V8 H56 V56 H8 Z", color: "#6b7280" },
  // sun
  solar: { path: "M32 14 A18 18 0 1 1 31.9 14 Z", color: "#ca8a04" },
  // three blades
  wind: { path: "M30 30 L32 2 L34 30 L58 44 L33 34 L33 62 H31 V34 L6 44 Z", color: "#0d9488" },
  // wave
  hydro: { path: "M2 30 C12 20 20 20 32 30 C44 40 52 40 62 30 V50 C52 60 44 60 32 50 C20 40 12 40 2 50 Z", color: "#2563eb" },
};

/** Where the "typical pollutants" of each type come from (docs/industries.md). */
export const POLLUTANT_SOURCE: Partial<Record<IndustryType, string>> = {
  coal_power: "MoEFCC notification S.O. 3305(E), 7 Dec 2015 (emission limits for thermal power plants)",
  gas_power: "US EPA AP-42, section 3.1 (stationary gas turbines)",
  other_power: "US EPA AP-42, section 1.6 (wood residue combustion)",
  steel: "US EPA AP-42, sections 12.2 (coke) and 12.5 (iron and steel)",
  cement: "US EPA AP-42, section 11.6 (Portland cement)",
  refinery: "US EPA AP-42, section 5.1 (petroleum refining)",
  fertilizer: "US EPA AP-42, sections 8.1 (ammonia) and 8.2 (urea)",
  chemical_pharma: "US EPA AP-42, chapter 6 (organic chemical process industry)",
  metal_alloy: "US EPA AP-42, section 12.4 (ferroalloys)",
  port: "US EPA AP-42, section 13.2.4 (handling and storage piles)",
  brick_kiln: "US EPA AP-42, section 11.3 (bricks)",
  wastewater: "US EPA AP-42, section 4.3 (wastewater treatment)",
};

/** Legend order: the polluting types, then renewables. */
export const LEGEND_TYPES: IndustryType[] = [
  "coal_power", "gas_power", "steel", "cement", "refinery", "fertilizer", "chemical_pharma",
  "metal_alloy", "port", "brick_kiln", "industrial_estate", "wastewater", "other_industry", "other_power",
];
export const RENEWABLE_TYPES: IndustryType[] = ["solar", "wind", "hydro"];

/** Zoom from which each tier is drawn. */
export const TIER_ZOOM: Record<number, number> = { 1: 0, 2: 9, 3: 11 };

export function visibleSites(sites: IndustrySite[], zoom: number, renewables: boolean): IndustrySite[] {
  return sites.filter((s) => (s.renewable ? renewables : s.tier != null && zoom >= TIER_ZOOM[s.tier]));
}

/** Icon size in pixels: tier-1 power plants by capacity, others by tier. */
export function siteSize(s: IndustrySite): number {
  if (s.renewable) return 13;
  if (s.tier === 1) {
    if (s.capacity_mw != null) return 16 + 12 * Math.sqrt(Math.min(s.capacity_mw, 2400) / 2400);
    return 22;
  }
  return s.tier === 2 ? 16 : 12;
}

export const CLUSTER_COLOR: Record<IndustryCluster["family"], string> = {
  coal_power: "#3f3f46",
  gas_power: "#ea580c",
  steel_metal: "#1d4ed8",
  cement: "#78716c",
  chemical: "#7e22ce",
  port: "#0369a1",
};

export function hexRgb(hex: string): [number, number, number] {
  const n = parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

/** The same shapes as deck.gl mask icons. */
export function maskIcon(path: string) {
  return {
    url: "data:image/svg+xml;charset=utf-8," +
      encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><path d="${path}" fill="#fff" fill-rule="evenodd"/></svg>`),
    width: 64,
    height: 64,
    mask: true,
  };
}

/** Cluster outline bounds [[w, s], [e, n]] (to zoom in on a tap). */
export function clusterBounds(c: IndustryCluster): [[number, number], [number, number]] {
  const lons = c.outline.map((p) => p[0]);
  const lats = c.outline.map((p) => p[1]);
  return [[Math.min(...lons), Math.min(...lats)], [Math.max(...lons), Math.max(...lats)]];
}
