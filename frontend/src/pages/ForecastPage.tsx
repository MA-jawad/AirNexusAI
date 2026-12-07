import { useMemo } from "react";
import { catName, currentLang, tr } from "../i18n";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import type { ForecastSet } from "../api/types";
import LineChart, { type LineSeries } from "../components/LineChart";
import { useApi } from "../hooks/useApi";
import { CATEGORIES } from "../lib/aqi";
import { addHours, ago, formatIST } from "../lib/time";
import Info from "../components/Info";

const HORIZONS = [6, 12, 24] as const;
const DEFAULT_CITY = "Vijayawada";
const COMPASS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
const HOUR_MS = 3_600_000;
const IST_MS = 5.5 * HOUR_MS;

function CategoryChip({ name }: { name: string }) {
  const c = CATEGORIES.find((k) => k.name === name);
  return c ? (
    <span className="rounded px-1.5 py-0.5 text-xs font-semibold" style={{ background: c.color, color: c.ink }}>{catName(name)}</span>
  ) : null;
}

function Card({ title, children, note }: { title: string; children: React.ReactNode; note?: React.ReactNode }) {
  return (
    <section className="rounded-2xl border border-neutral-200 bg-white p-4 sm:p-5 dark:border-neutral-800 dark:bg-neutral-900">
      <h2 className="flex items-center gap-1.5 text-lg font-semibold">
        {title}
        {note && <Info label={title}>{note}</Info>}
      </h2>
      <div className="mt-4">{children}</div>
    </section>
  );
}

export default function ForecastPage() {
  const [params, setParams] = useSearchParams();
  const stations = useApi(() => api.stations(), []);
  const sets = useApi(() => Promise.all(HORIZONS.map((h) => api.forecast(h))), []);

  const withForecast = useMemo(() => {
    const ids = new Set(sets.data?.[0]?.stations.map((s) => s.station_id) ?? []);
    return (stations.data?.stations ?? [])
      .filter((s) => ids.has(s.id))
      .sort((a, b) => `${a.city} ${a.station}`.localeCompare(`${b.city} ${b.station}`));
  }, [stations.data, sets.data]);
  const wanted = Number(params.get("station"));
  const station =
    withForecast.find((s) => s.id === wanted) ??
    withForecast.find((s) => s.city === DEFAULT_CITY) ??
    withForecast[0];

  const issued = sets.data?.[0]?.issued_utc;
  const lastValid = sets.data?.[sets.data.length - 1]?.valid_utc;
  const series = useApi(
    () => (station && lastValid ? api.series(station.id, { end: lastValid, days: 3 }) : Promise.resolve(undefined)),
    [station?.id, lastValid],
  );

  const rows = useMemo(
    () =>
      station && sets.data
        ? sets.data.map((set: ForecastSet) => ({ set, fc: set.stations.find((s) => s.station_id === station.id) }))
        : [],
    [station, sets.data],
  );
  const now = rows[0]?.fc?.pm25_now ?? null;

  const chart: LineSeries[] = useMemo(() => {
    if (!issued || !rows.length) return [];
    const t0 = Date.parse(issued);
    const observed = series.data
      ? series.data.times_utc.map((t, i) => ({ x: Date.parse(t), y: series.data!.values.pm25?.[i] ?? null }))
      : [];
    const fcPoints = [{ x: t0, y: now }, ...rows.map(({ set, fc }) => ({ x: Date.parse(set.valid_utc), y: fc?.pm25_forecast ?? null }))];
    return [
      { key: "observed", name: tr("fc.measured"), color: "var(--series-1)", points: observed },
      { key: "xgb", name: tr("fc.series"), color: "var(--series-2)", points: fcPoints, markers: true },
    ];
  }, [issued, rows, series.data, now]);

  const error = sets.error ?? stations.error;
  const ageHours = issued ? (Date.now() - Date.parse(addHours(issued, 1))) / HOUR_MS : null;

  return (
    <div className="mx-auto max-w-6xl space-y-6 px-4 py-8">
      <header>
        <h1 className="flex items-center gap-2 text-2xl font-bold tracking-tight sm:text-3xl">
          {tr("fc.title")}
          <Info label={tr("fc.title")}>
            Each station's PM2.5 6, 12 and 24 hours after its newest reading, from an XGBoost model that uses the past day of
            PM2.5 and weather, the weather forecast and the time of day and year.
          </Info>
        </h1>
        {currentLang() === "te" && <p className="mt-1 text-xs text-neutral-500">{tr("page.englishOnly")}</p>}
        <p className="mt-2 max-w-3xl text-neutral-700 dark:text-neutral-300">PM2.5 at each station 6, 12 and 24 hours ahead.</p>
      </header>

      {error && (
        <p role="alert" className="rounded-xl bg-amber-50 p-3 text-sm text-amber-900 dark:bg-amber-950 dark:text-amber-200">
          {tr("fc.unavailable")}
        </p>
      )}

      {withForecast.length > 0 && (
        <div className="flex flex-wrap items-center gap-3">
          <label htmlFor="station" className="text-sm font-semibold">{tr("fc.station")}</label>
          <select
            id="station"
            value={station?.id}
            onChange={(e) => setParams({ station: e.target.value }, { replace: true })}
            className="min-h-10 rounded-lg border border-neutral-300 bg-white px-3 text-sm dark:border-neutral-700 dark:bg-neutral-900"
          >
            {withForecast.map((s) => (
              <option key={s.id} value={s.id}>{s.city} · {s.station}</option>
            ))}
          </select>
          {issued && (
            <span className="text-sm text-neutral-600 dark:text-neutral-400">
              {tr("fc.from", { when: formatIST(addHours(issued, 1), "dayTime") })}
              {ageHours != null && ageHours > 3 && tr("fc.paused", { ago: ago(ageHours) })}
            </span>
          )}
        </div>
      )}

      {station && (
        <Card
          title={`${station.city} · ${station.station}`}
          note="Measured hourly PM2.5 (µg/m³) up to the forecast, then the forecasts. If data after the forecast has arrived, the measured line continues, so you can see how it did."
        >
          <LineChart
            series={chart}
            unit="µg/m³"
            formatX={(x) => formatIST(new Date(x).toISOString(), "dayTime")}
            formatXLong={(x) => `${formatIST(new Date(x).toISOString(), "dayTime")} IST`}
            refLines={[{ y: 60, label: "CPCB 24-h limit 60" }]}
            tickFilter={(x) => {
              const h = new Date(x + IST_MS).getUTCHours(); // hour labels: hh:30 UTC = hh:00 IST
              return new Date(x + IST_MS).getUTCMinutes() === 0 && (h === 0 || h === 12);
            }}
            marker={issued ? { x: Date.parse(issued), label: "forecast made" } : undefined}
            ariaLabel={`PM2.5 at ${station.city}, ${station.station}: measured and forecast`}
          />
          <div className="mt-4 overflow-x-auto">
            <table className="w-full min-w-[28rem] text-sm">
              <thead>
                <tr className="border-b border-neutral-200 text-left text-xs text-neutral-500 dark:border-neutral-700 dark:text-neutral-400">
                  <th className="py-1.5 pr-2 font-medium">{tr("fc.ahead")}</th>
                  <th className="py-1.5 pr-2 font-medium">{tr("fc.hour")}</th>
                  <th className="py-1.5 pr-2 font-medium">{tr("fc.value")}</th>
                  <th className="py-1.5 font-medium">{tr("fc.wind")}</th>
                </tr>
              </thead>
              <tbody className="tabular-nums">
                {rows.map(({ set, fc }) => (
                  <tr key={set.horizon_h} className="border-b border-neutral-100 last:border-0 dark:border-neutral-800">
                    <td className="py-2 pr-2">{set.horizon_h} h</td>
                    <td className="py-2 pr-2">{formatIST(set.valid_utc, "dayTime")}</td>
                    <td className="py-2 pr-2">
                      {fc ? (
                        <span className="flex items-center gap-2"><span className="font-semibold">{Math.round(fc.pm25_forecast)} µg/m³</span><CategoryChip name={fc.category} /></span>
                      ) : "–"}
                    </td>
                    <td className="py-2">
                      {fc?.wind_speed != null && fc.wind_direction != null
                        ? `${fc.wind_speed.toFixed(1)} m/s from ${COMPASS[Math.round(fc.wind_direction / 45) % 8]}`
                        : "–"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="mt-3 text-sm">
            <Link to={`/map?view=12&station=${station.id}`} className="font-semibold text-blue-700 hover:underline dark:text-blue-300">
              See all stations' forecasts and the wind on the map →
            </Link>
          </p>
        </Card>
      )}
    </div>
  );
}
