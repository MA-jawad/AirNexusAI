// CPCB National AQI categories (docs/aqi_method.md).
// Colours: CPCB's AQI calculator (AQI-Calculator.xls), except Poor. The calculator's gold
// #FFCC00 is too close to Moderate's yellow even for normal vision (ΔE 12.6, floor 15), so
// Poor uses orange #FF9900, the colour name CPCB's bulletins give it (ΔE 19.6; colour-blind
// separation 9.0). Light colours are low-contrast on the map, so dots get a dark outline
// and numbers/names always accompany the colour.

export type CategoryName =
  | "Good"
  | "Satisfactory"
  | "Moderate"
  | "Poor"
  | "Very Poor"
  | "Severe";

export interface Category {
  name: CategoryName;
  range: string;
  max: number; // highest AQI in the category (Severe: Infinity)
  color: string;
  ink: string; // text colour on top of `color`
  health: string; // CPCB's "possible health impact" (from the calculator)
}

const DARK = "#111827";
const WHITE = "#ffffff";

export const CATEGORIES: Category[] = [
  { name: "Good", range: "0–50", max: 50, color: "#008000", ink: WHITE,
    health: "Minimal impact" },
  { name: "Satisfactory", range: "51–100", max: 100, color: "#99CC00", ink: DARK,
    health: "Minor breathing discomfort to sensitive people" },
  { name: "Moderate", range: "101–200", max: 200, color: "#FFFF00", ink: DARK,
    health: "Breathing discomfort to the people with lungs, asthma and heart diseases" },
  { name: "Poor", range: "201–300", max: 300, color: "#FF9900", ink: DARK,
    health: "Breathing discomfort to most people on prolonged exposure" },
  { name: "Very Poor", range: "301–400", max: 400, color: "#FF0000", ink: WHITE,
    health: "Respiratory illness on prolonged exposure" },
  { name: "Severe", range: "401+", max: Infinity, color: "#993300", ink: WHITE,
    health: "Respiratory effects even on healthy people" },
];

// Stations without a recent AQI.
export const NO_DATA = { color: "#D1D5DB", line: "#6B7280", ink: DARK };

/** The AQI as shown to people: "500+" above 500 (like the API's aqi_display). */
export function aqiText(aqi: number): string {
  return aqi > 500 ? "500+" : String(aqi);
}

export function categoryOf(aqi: number): Category {
  return CATEGORIES.find((c) => aqi <= c.max) ?? CATEGORIES[CATEGORIES.length - 1];
}

export type RGB = [number, number, number];

export function rgb(hex: string): RGB {
  const n = parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

export const POLLUTANT_LABELS: Record<string, string> = {
  pm25: "PM2.5",
  pm10: "PM10",
  no2: "NO₂",
  so2: "SO₂",
  co: "CO",
  o3: "O₃",
  nh3: "NH₃",
};
