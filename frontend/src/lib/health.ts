// Health advice per CPCB AQI category (docs/i18n.md): CPCB's "possible health impact"
// text, plus our simple advice for sensitive groups and for everyone (in i18n/strings.ts,
// keys health.s.* and health.e.*). General guidance, not medical advice.

import { CATEGORIES, type CategoryName } from "./aqi";

// PM2.5 (µg/m³, 24-h) at the top of each CPCB category: the PM2.5 sub-index breakpoints.
const PM25_TOPS = [30, 60, 90, 120, 250, Infinity];

/** The CPCB category whose PM2.5 sub-index range holds `pm25`. */
export function categoryForPm25(pm25: number): CategoryName {
  const i = PM25_TOPS.findIndex((top) => Math.round(pm25) <= top);
  return CATEGORIES[i < 0 ? CATEGORIES.length - 1 : i].name;
}
