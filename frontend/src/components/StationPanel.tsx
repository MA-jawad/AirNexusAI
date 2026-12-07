import { useEffect, useMemo, useState } from "react";
import { api } from "../api/client";
import type { Series, Station } from "../api/types";
import { useApi } from "../hooks/useApi";
import { aqiText, CATEGORIES, categoryOf, NO_DATA, POLLUTANT_LABELS } from "../lib/aqi";
import { catName, useT } from "../i18n";
import { formatIST, sameHour, untilOf } from "../lib/time";
import HealthAdvice from "./HealthAdvice";
import Info from "./Info";
import TimeSeriesChart from "./TimeSeriesChart";

const POLLUTANTS = ["pm25", "pm10", "no2", "so2", "co", "o3"] as const;
const METRICS = ["aqi", ...POLLUTANTS] as const;
type Metric = (typeof METRICS)[number];
const AQI_BANDS = CATEGORIES.map((c, i) => ({
  from: i === 0 ? 0 : CATEGORIES[i - 1].max,
  to: Number.isFinite(c.max) ? c.max : 10_000,
  color: c.color,
}));

function metricLabel(m: Metric): string {
  return m === "aqi" ? "AQI" : POLLUTANT_LABELS[m];
}

function metricValues(s: Series, m: Metric): (number | null)[] {
  return m === "aqi" ? s.aqi : s.values[m];
}

/** Mean and max of the metric per IST day (the chart's table view), newest day first.
 * An hour counts for the day it starts in (23:00-24:00 IST is still that day). */
function dailyRows(s: Series, m: Metric) {
  const days = new Map<string, number[]>();
  metricValues(s, m).forEach((v, i) => {
    if (v == null) return;
    const day = formatIST(s.times_utc[i], "day");
    days.set(day, [...(days.get(day) ?? []), v]);
  });
  return [...days.entries()]
    .map(([day, vs]) => ({ day, hours: vs.length, mean: vs.reduce((a, b) => a + b, 0) / vs.length, max: Math.max(...vs) }))
    .reverse();
}

function SubIndexDot({ value }: { value: number | null }) {
  const color = value == null ? NO_DATA.color : categoryOf(Math.round(value)).color;
  return <span className="inline-block size-2.5 rounded-full ring-1 ring-black/40" style={{ backgroundColor: color }} aria-hidden="true" />;
}

interface Props {
  station: Station;
  onClose: () => void;
  /** Selected past hour (UTC label of an IST clock hour), or null for the latest data. */
  time: string | null;
  /** Last hour of the history to load: the time slider's window (latest view: the default). */
  seriesEnd?: string;
  /** Desktop: distance from the top of the screen (the panel sits under the header). */
  top?: number;
  /** Phones: distance from the bottom (the sheet sits on top of the time bar). */
  bottom?: number;
}

export default function StationPanel({ station, onClose, time, seriesEnd, top, bottom }: Props) {
  const [days, setDays] = useState<7 | 30>(7);
  const [metric, setMetric] = useState<Metric>("aqi");
  const [showTable, setShowTable] = useState(false);
  const t = useT();
  const series = useApi(
    () => api.series(station.id, { days, end: seriesEnd }),
    [station.id, days, seriesEnd],
  );
  const s = series.data?.station_id === station.id ? series.data : undefined;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  // The hour the panel describes: the slider's hour, or the station's latest AQI.
  const end = !s ? -1 : time == null ? s.times_utc.length - 1 : s.times_utc.findIndex((t) => sameHour(t, time));
  // Grey "last AQI" whenever the newest AQI is not current; the "no recent data" note only
  // for a silent station (one reporting again has no 24-h AQI for some hours).
  const stale = time == null && !station.aqi_current;
  const silent = time == null && station.status !== "active";
  const hero =
    time == null
      ? station.latest && { aqi: station.latest.aqi, prominent: station.latest.prominent, until: station.latest.until_utc }
      : s && end >= 0 && { aqi: s.aqi[end], prominent: s.prominent[end], until: untilOf(s.times_utc[end]) };
  const cat = hero && hero.aqi != null ? categoryOf(hero.aqi) : null;
  const unit = metric === "aqi" ? "" : (s?.units[metric] ?? "");
  const rows = useMemo(() => (s && showTable ? dailyRows(s, metric) : []), [s, metric, showTable]);
  const digits = metric === "co" ? 2 : metric === "aqi" ? 0 : 1;

  return (
    <aside
      aria-label={`${station.city}, ${station.station}`}
      className="pointer-events-auto absolute inset-x-0 bottom-0 z-10 max-h-[55dvh] overflow-y-auto rounded-t-2xl bg-white shadow-2xl sm:inset-x-auto sm:bottom-3 sm:left-3 sm:max-h-none sm:w-96 sm:rounded-2xl"
      style={top != null ? { top } : bottom != null ? { bottom } : undefined}
    >
      <div className="sticky top-0 z-10 flex items-start gap-2 bg-white px-4 pb-2 pt-3">
        <div className="min-w-0 flex-1">
          <h2 className="truncate text-base font-semibold text-neutral-900">{station.city}</h2>
          <p className="truncate text-sm text-neutral-600">{station.station}</p>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="-mr-2 -mt-1 flex size-11 shrink-0 items-center justify-center rounded-full text-xl text-neutral-600 hover:bg-neutral-100"
          aria-label={t("station.close")}
        >
          ×
        </button>
      </div>

      <div className="space-y-4 px-4 pb-4">
        {/* AQI at the hour shown */}
        {hero && hero.aqi != null && cat ? (
          <section className="flex items-center gap-3">
            <span
              className="flex h-16 min-w-16 items-center justify-center rounded-2xl px-3 text-3xl font-semibold"
              style={{ backgroundColor: stale ? NO_DATA.color : cat.color, color: stale ? NO_DATA.ink : cat.ink }}
            >
              {aqiText(hero.aqi)}
            </span>
            <div className="min-w-0 text-sm">
              <p className="font-semibold text-neutral-900">
                {catName(cat.name)}
                {hero.prominent && (
                  <span className="font-normal text-neutral-600">{t("station.main", { p: POLLUTANT_LABELS[hero.prominent] ?? hero.prominent })}</span>
                )}
              </p>
              <p className="text-xs text-neutral-500">
                {stale ? t("station.last", { when: formatIST(hero.until) }) : t("station.upTo", { when: formatIST(hero.until) })}
              </p>
            </div>
          </section>
        ) : (
          !(stale && !silent) && (
            <p className="text-sm text-neutral-600">
              {time != null && !s ? t("common.loading") : time != null ? t("station.noHour") : t("station.noAqi")}
            </p>
          )
        )}
        {silent && station.latest && (
          <p className="rounded-lg bg-neutral-100 px-3 py-2 text-xs text-neutral-700">{t("station.stale")}</p>
        )}
        {stale && !silent && (
          <p className="rounded-lg bg-neutral-100 px-3 py-2 text-xs text-neutral-700">{t("station.noAqiYet")}</p>
        )}
        {hero && hero.aqi != null && cat && !stale && (
          <HealthAdvice compact category={cat.name} basis={t("health.basis.station", { cat: catName(cat.name) })} />
        )}

        {/* Pollutants at the latest hour */}
        <section>
          <h3 className="mb-1 text-sm font-semibold text-neutral-900">{t("station.pollutants")}</h3>
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-neutral-500">
                <th className="py-1 font-normal">{t("station.pollutant")}</th>
                <th className="py-1 text-right font-normal">{t("station.value")}</th>
                <th className="py-1 text-right font-normal">{t("station.subIndex")}</th>
              </tr>
            </thead>
            <tbody className="tabular-nums">
              {POLLUTANTS.map((p) => {
                const value = s ? s.values[p][end] : null;
                const si = s ? s.sub_index[p][end] : null;
                const main = s?.prominent[end] === p;
                return (
                  <tr key={p} className={`border-t border-neutral-100 ${main ? "font-semibold text-neutral-900" : "text-neutral-700"}`}>
                    <td className="py-1.5">{POLLUTANT_LABELS[p]}</td>
                    <td className="py-1.5 text-right">
                      {value != null ? value.toLocaleString("en-IN", { maximumFractionDigits: p === "co" ? 2 : 1 }) : "–"}{" "}
                      <span className="text-xs font-normal text-neutral-500">{s?.units[p]}</span>
                    </td>
                    <td className="py-1.5 text-right">
                      <span className="inline-flex items-center gap-1.5">
                        {si != null ? Math.round(si) : "–"} <SubIndexDot value={si} />
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <p className="mt-1 flex items-center gap-1 text-xs leading-snug text-neutral-500">
            {s && end >= 0 ? t("station.at", { when: formatIST(untilOf(s.times_utc[end]), "dayTime") }) : ""}
            <Info label={t("station.subNoteLabel")}>{t("station.subNote")}</Info>
          </p>
        </section>

        {/* History chart */}
        <section>
          <div className="mb-2 flex flex-wrap items-center gap-1.5">
            <div className="mr-1 inline-flex rounded-lg bg-neutral-100 p-0.5" role="group" aria-label={t("station.period")}>
              {([7, 30] as const).map((d) => (
                <button
                  key={d}
                  type="button"
                  onClick={() => setDays(d)}
                  aria-pressed={days === d}
                  className={`min-h-11 rounded-md px-2.5 text-xs font-semibold ${days === d ? "bg-white text-neutral-900 shadow-sm" : "text-neutral-600"}`}
                >
                  {t("station.days", { n: d })}
                </button>
              ))}
            </div>
            {METRICS.map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => setMetric(m)}
                aria-pressed={metric === m}
                className={`min-h-11 min-w-11 rounded-full px-2.5 text-xs font-semibold ${metric === m ? "bg-neutral-900 text-white" : "bg-neutral-100 text-neutral-700"}`}
              >
                {metricLabel(m)}
              </button>
            ))}
          </div>
          <h3 className="text-sm font-semibold text-neutral-900">
            {metricLabel(metric)}
            {unit && <span className="font-normal text-neutral-500"> ({unit})</span>}
            <span className="font-normal text-neutral-500">{t("station.hourly")}</span>
          </h3>
          <div className={series.loading ? "opacity-50 transition-opacity" : "transition-opacity"}>
            {s ? (
              <TimeSeriesChart
                times={s.times_utc}
                values={metricValues(s, metric)}
                label={metricLabel(metric)}
                unit={unit}
                digits={digits}
                bands={metric === "aqi" ? AQI_BANDS : undefined}
                markIndex={time != null && end >= 0 ? end : undefined}
                describe={metric === "aqi" ? (v) => catName(categoryOf(Math.round(v)).name) : undefined}
              />
            ) : (
              <p className="py-8 text-center text-sm text-neutral-500">{series.error ? t("station.noHistory") : t("common.loading")}</p>
            )}
          </div>
          <p className="flex items-center gap-1 text-xs leading-snug text-neutral-500">
            {metric === "aqi" ? t("station.bands") : t("station.asMeasured")}
            <Info label={t("station.chartLabel")}>{t("station.gaps")}</Info>
          </p>
          <button type="button" onClick={() => setShowTable((t) => !t)} aria-expanded={showTable} className="mt-1 min-h-11 text-xs font-semibold text-blue-700">
            {showTable ? t("station.hideTable") : t("station.showTable")}
          </button>
          {showTable && (
            <table className="w-full text-xs tabular-nums">
              <thead>
                <tr className="text-left text-neutral-500">
                  <th className="py-1 font-normal">{t("station.day")}</th>
                  <th className="py-1 text-right font-normal">{t("station.mean")}</th>
                  <th className="py-1 text-right font-normal">{t("station.max")}</th>
                  <th className="py-1 text-right font-normal">{t("station.hours")}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.day} className="border-t border-neutral-100 text-neutral-700">
                    <td className="py-1">{r.day}</td>
                    <td className="py-1 text-right">{r.mean.toFixed(digits)}</td>
                    <td className="py-1 text-right">{r.max.toFixed(digits)}</td>
                    <td className="py-1 text-right">{r.hours}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      </div>
    </aside>
  );
}
