// The API speaks UTC; people read IST (Asia/Kolkata). Dates follow the chosen language
// (Telugu month names in te-IN; digits stay 0-9).
import { currentLang, tr } from "../i18n";

const IST = "Asia/Kolkata";

function formatsFor(locale: string) {
  return {
    datetime: new Intl.DateTimeFormat(locale, {
      timeZone: IST, day: "numeric", month: "short", year: "numeric",
      hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    }),
    dayTime: new Intl.DateTimeFormat(locale, {
      timeZone: IST, day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
      hourCycle: "h23",
    }),
    day: new Intl.DateTimeFormat(locale, { timeZone: IST, day: "numeric", month: "short" }),
    time: new Intl.DateTimeFormat(locale, { timeZone: IST, hour: "2-digit", minute: "2-digit", hourCycle: "h23" }),
  };
}
const FORMATS = { en: formatsFor("en-IN"), te: formatsFor("te-IN") };

/** "6 Oct 2026, 00:00" (datetime), "6 Oct, 00:00" (dayTime), "6 Oct" (day) or "00:00" (time), in IST. */
export function formatIST(iso: string, style: keyof (typeof FORMATS)["en"] = "datetime"): string {
  return FORMATS[currentLang()][style].format(new Date(iso));
}

/** "just now", "5 hours ago", "4 days ago". */
export function ago(hours: number): string {
  if (hours < 1) return tr("time.justNow");
  const h = Math.round(hours);
  if (hours < 48) return h === 1 ? tr("time.hourAgo") : tr("time.hoursAgo", { n: h });
  return tr("time.daysAgo", { n: Math.round(hours / 24) });
}

const HOUR_MS = 3_600_000;

/** An hour label (start, UTC) -> the end of that hour: the "data up to" time people see. */
export function untilOf(hourStartIso: string): string {
  return new Date(Date.parse(hourStartIso) + HOUR_MS).toISOString();
}

/** Shift an ISO time by whole hours. */
export function addHours(iso: string, hours: number): string {
  return new Date(Date.parse(iso) + hours * HOUR_MS).toISOString();
}

/** IST calendar date (YYYY-MM-DD) of a time, e.g. for <input type="date">. */
export function istDate(iso: string): string {
  return new Date(Date.parse(iso) + 5.5 * HOUR_MS).toISOString().slice(0, 10);
}

/** API times end in "Z"; JavaScript writes ".000Z". Normalise so they compare as strings. */
export function sameHour(a: string, b: string): boolean {
  return Date.parse(a) === Date.parse(b);
}
