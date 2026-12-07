import { useLayoutEffect, useMemo, useRef, useState, type PointerEvent } from "react";
import { currentLang, tr } from "../i18n";
import { api } from "../api/client";
import type { Completeness, Trend } from "../api/types";
import LineChart, { type LineSeries } from "../components/LineChart";
import { useApi } from "../hooks/useApi";
import Info from "../components/Info";

const SLOTS = ["var(--series-1)", "var(--series-2)", "var(--series-3)", "var(--series-4)", "var(--series-5)"];
const MAX_LINES = SLOTS.length;
const DEFAULT_CITIES = ["Vijayawada", "Visakhapatnam", "Tirupati", "Rajamahendravaram"];
const DEFAULT_STATION_CITY = "Vijayawada";
const PARAMETERS = [
  ["pm25", "PM2.5"], ["pm10", "PM10"], ["no2", "NO₂"], ["so2", "SO₂"], ["co", "CO"], ["o3", "O₃"],
] as const;
const MONTH = new Intl.DateTimeFormat("en-IN", { month: "short", year: "numeric", timeZone: "UTC" });
const DAY = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

function Card({ title, note, children, controls }: { title: string; note?: React.ReactNode; children: React.ReactNode; controls?: React.ReactNode }) {
  return (
    <section className="rounded-2xl border border-neutral-200 bg-white p-4 sm:p-5 dark:border-neutral-800 dark:bg-neutral-900">
      <h2 className="flex items-center gap-1.5 text-lg font-semibold">
        {title}
        {note && <Info label={title}>{note}</Info>}
      </h2>
      {controls && <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2">{controls}</div>}
      <div className="mt-4">{children}</div>
    </section>
  );
}

function Segmented<T extends string>({ label, value, options, onChange }: { label: string; value: T; options: [T, string][]; onChange: (v: T) => void }) {
  return (
    <div role="group" aria-label={label} className="flex items-center gap-2">
      <span className="text-xs font-semibold text-neutral-600 dark:text-neutral-400">{label}</span>
      <div className="flex rounded-lg bg-neutral-100 p-0.5 dark:bg-neutral-800">
        {options.map(([v, text]) => (
          <button key={v} type="button" aria-pressed={v === value} onClick={() => onChange(v)}
            className={`min-h-8 rounded-md px-2.5 text-xs font-semibold ${v === value ? "bg-white text-neutral-900 shadow-sm dark:bg-neutral-600 dark:text-white" : "text-neutral-600 dark:text-neutral-300"}`}>
            {text}
          </button>
        ))}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------------------- trends

function Trends() {
  const [by, setBy] = useState<Trend["by"]>("all");
  const [freq, setFreq] = useState<Trend["freq"]>("month");
  // Picked cities and their colour slot: a city keeps its colour while it stays picked.
  const [picked, setPicked] = useState<Record<string, number>>(() => Object.fromEntries(DEFAULT_CITIES.map((c, i) => [c, i])));
  const [stationCity, setStationCity] = useState(DEFAULT_STATION_CITY);
  const trend = useApi(() => api.trend(by, freq), [by, freq]);
  const stationCities = useMemo(
    () => [...new Set((by === "station" ? trend.data?.series ?? [] : []).map((s) => s.name.split(" · ")[0]))].sort(),
    [by, trend.data],
  );

  const shown = useMemo(() => {
    const all = trend.data?.series ?? [];
    if (by === "all") return all;
    if (by === "city") return all.filter((s) => s.key in picked);
    return all.filter((s) => s.name.startsWith(`${stationCity} · `)).slice(0, MAX_LINES);
  }, [trend.data, by, picked, stationCity]);
  const series: LineSeries[] = useMemo(() => {
    const xs = (trend.data?.labels ?? []).map((d) => Date.parse(`${d}T00:00:00Z`));
    // Colour follows the entity, never its rank: cities keep their slot, stations their
    // place within the city.
    return shown.map((s, i) => ({
      key: s.key,
      name: s.name,
      color: by === "all" ? SLOTS[0] : by === "city" ? SLOTS[picked[s.key]] : SLOTS[i],
      points: xs.map((x, j) => ({ x, y: s.values[j] })),
    }));
  }, [shown, trend.data, by, picked]);

  const toggleCity = (c: string) =>
    setPicked((p) => {
      if (c in p) {
        const { [c]: _, ...rest } = p;
        return rest;
      }
      const used = new Set(Object.values(p));
      const free = SLOTS.findIndex((_, i) => !used.has(i));
      return free < 0 ? p : { ...p, [c]: free };
    });
  const nPicked = Object.keys(picked).length;
  const fmt = freq === "day" ? DAY : MONTH;

  return (
    <Card
      title="PM2.5 over time"
      note={`Mean of the valid hourly PM2.5 (µg/m³); a station-day counts with at least ${trend.data?.min_hours ?? 16} valid hours. "All AP" is the mean over the stations reporting that day (at least 3), so it shifts as stations open.`}
      controls={
        <>
          <Segmented label="Show" value={by} onChange={setBy} options={[["all", "All AP"], ["city", "Per city"], ["station", "Per station"]]} />
          <Segmented label="Each point" value={freq} onChange={setFreq} options={[["month", "Month"], ["week", "Week"], ["day", "Day"]]} />
          {by === "station" && (
            <label className="flex items-center gap-2 text-xs font-semibold text-neutral-600 dark:text-neutral-400">
              City
              <select value={stationCity} onChange={(e) => setStationCity(e.target.value)}
                className="min-h-8 rounded-lg border border-neutral-300 bg-white px-2 text-xs text-neutral-900 dark:border-neutral-700 dark:bg-neutral-900 dark:text-neutral-100">
                {stationCities.map((c) => <option key={c}>{c}</option>)}
              </select>
            </label>
          )}
        </>
      }
    >
      {by === "city" && (
        <div className="mb-3 flex flex-wrap gap-1.5" role="group" aria-label={`Cities (up to ${MAX_LINES})`}>
          {(trend.data?.series ?? []).map((s) => {
            const on = s.key in picked;
            return (
              <button key={s.key} type="button" aria-pressed={on} onClick={() => toggleCity(s.key)}
                disabled={!on && nPicked >= MAX_LINES}
                className={`min-h-8 rounded-full border px-3 text-xs font-medium disabled:opacity-40 ${on ? "border-blue-600 bg-blue-50 text-blue-900 dark:border-blue-400 dark:bg-blue-950 dark:text-blue-100" : "border-neutral-300 text-neutral-700 dark:border-neutral-700 dark:text-neutral-300"}`}>
                {s.name}
              </button>
            );
          })}
        </div>
      )}
      {trend.error ? (
        <p className="text-sm text-amber-800 dark:text-amber-300">{tr("ex.trendError")}</p>
      ) : (
        <LineChart
          series={series}
          unit="µg/m³"
          formatX={(x) => fmt.format(new Date(x))}
          formatXLong={(x) => (freq === "week" ? `Week of ${DAY.format(new Date(x))}` : fmt.format(new Date(x)))}
          refLines={[{ y: 60, label: "CPCB 24-h limit 60" }]}
          height={300}
          ariaLabel="PM2.5 over time"
        />
      )}
    </Card>
  );
}

// -------------------------------------------------------------------------- completeness

function CompletenessGrid({ data }: { data: Completeness }) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(800);
  const [hover, setHover] = useState<{ row: number; col: number } | null>(null);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setWidth(el.clientWidth));
    ro.observe(el);
    setWidth(el.clientWidth);
    return () => ro.disconnect();
  }, []);
  const labelW = Math.min(190, Math.max(110, width * 0.3));
  const plotW = Math.max(50, width - labelW - 8);
  const rowH = 18;
  const cellW = plotW / data.days;
  const day0 = Date.parse(`${data.start}T00:00:00Z`);
  const dayText = (i: number) => DAY.format(new Date(day0 + i * 86_400_000));
  const months = useMemo(() => {
    const out: { i: number; text: string }[] = [];
    for (let i = 0; i < data.days; i++) {
      const d = new Date(day0 + i * 86_400_000);
      if (d.getUTCDate() === 1) out.push({ i, text: MONTH.format(d).split(" ")[0] });
    }
    return out;
  }, [data.days, day0]);
  const height = data.stations.length * rowH + 20;

  const onMove = (e: PointerEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const col = Math.floor((e.clientX - r.left - labelW) / cellW);
    const row = Math.floor((e.clientY - r.top) / rowH);
    setHover(col >= 0 && col < data.days && row >= 0 && row < data.stations.length ? { row, col } : null);
  };
  const h = hover ? data.stations[hover.row] : null;
  const hv = h && hover ? h.daily[hover.col] : undefined;

  return (
    <div ref={box} className="relative">
      <svg width={width} height={height} role="img" aria-label="Daily data completeness per station (table below)"
        onPointerMove={onMove} onPointerLeave={() => setHover(null)} className="touch-pan-y">
        <defs>
          <pattern id="not-yet" width="4" height="4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <line x1="0" y1="0" x2="0" y2="4" stroke="var(--chart-grid)" strokeWidth="2" />
          </pattern>
        </defs>
        {data.stations.map((s, r) => (
          <g key={s.id} transform={`translate(0 ${r * rowH})`}>
            <text x={labelW - 6} y={rowH / 2} dy="0.32em" textAnchor="end" fontSize="11" fill="var(--chart-text)">
              {`${s.city} · ${s.station}`.slice(0, Math.floor(labelW / 6))}
            </text>
            <rect x={labelW} y={1} width={plotW} height={rowH - 2} fill="var(--seq-0)" />
            {s.daily.map((v, c) =>
              v == null ? (
                <rect key={c} x={labelW + c * cellW} y={1} width={cellW + 0.5} height={rowH - 2} fill="url(#not-yet)" />
              ) : v > 0 ? (
                <rect key={c} x={labelW + c * cellW} y={1} width={cellW + 0.5} height={rowH - 2} fill="var(--seq-1)" fillOpacity={v / 100} />
              ) : null,
            )}
          </g>
        ))}
        {months.map((m) => (
          <text key={m.i} x={labelW + m.i * cellW} y={height - 4} fontSize="10" fill="var(--chart-muted)">{m.text}</text>
        ))}
        {hover && <rect x={labelW + hover.col * cellW - 1} y={hover.row * rowH} width={Math.max(cellW, 2) + 2} height={rowH} fill="none" stroke="var(--chart-text)" />}
      </svg>
      {h && hover && (
        <div role="status" className="pointer-events-none absolute z-10 rounded-lg border border-neutral-200 bg-white px-2.5 py-1.5 text-xs shadow-md dark:border-neutral-700 dark:bg-neutral-800"
          style={{ top: hover.row * rowH + rowH + 4, left: Math.min(labelW + hover.col * cellW, width - 200) }}>
          <div className="font-semibold">{h.city} · {h.station}</div>
          <div>{dayText(hover.col)}: {hv == null ? "not started yet" : `${hv} % of hours with valid PM2.5`}</div>
        </div>
      )}
      <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-neutral-600 dark:text-neutral-400">
        <span className="flex items-center gap-1.5">
          0 %
          <span className="inline-block h-2.5 w-24 rounded-sm" style={{ background: "linear-gradient(to right, var(--seq-0), var(--seq-1))" }} aria-hidden="true" />
          100 % of the day's hours
        </span>
        <span className="flex items-center gap-1.5">
          <svg width="16" height="10" aria-hidden="true"><rect width="16" height="10" fill="url(#not-yet)" /></svg>
          before the station started
        </span>
      </div>
    </div>
  );
}

function CompletenessCard() {
  const data = useApi(() => api.completeness(), []);
  const d = data.data;
  return (
    <Card
      title="Data completeness"
      note={d ? `Share of each day's 24 hours with a valid PM2.5 reading, ${DAY.format(new Date(`${d.start}T00:00:00Z`))} – ${DAY.format(new Date(`${d.end}T00:00:00Z`))}. Pale days are gaps (feed outages, maintenance, or hours removed by the checks below).` : undefined}
    >
      {data.error && <p className="text-sm text-amber-800 dark:text-amber-300">{tr("ex.complError")}</p>}
      {d && (
        <>
          <CompletenessGrid data={d} />
          <details className="mt-4 text-sm">
            <summary className="cursor-pointer font-semibold">{tr("ex.complTable")}</summary>
            <div className="mt-2 overflow-x-auto">
              <table className="w-full min-w-[30rem]">
                <thead>
                  <tr className="border-b border-neutral-200 text-left text-xs text-neutral-500 dark:border-neutral-700 dark:text-neutral-400">
                    <th className="py-1.5 pr-2 font-medium">{tr("ex.station")}</th>
                    <th className="py-1.5 pr-2 font-medium">{tr("ex.firstData")}</th>
                    <th className="py-1.5 pr-2 text-right font-medium">{tr("ex.thisPeriod")}</th>
                    <th className="py-1.5 text-right font-medium">{tr("ex.sinceFirst")}</th>
                  </tr>
                </thead>
                <tbody className="tabular-nums">
                  {d.stations.map((s) => (
                    <tr key={s.id} className="border-b border-neutral-100 last:border-0 dark:border-neutral-800">
                      <td className="py-1.5 pr-2">{s.city} · {s.station}</td>
                      <td className="py-1.5 pr-2">{s.first_day ? DAY.format(new Date(`${s.first_day}T00:00:00Z`)) : "–"}</td>
                      <td className="py-1.5 pr-2 text-right">{s.pct_period != null ? `${s.pct_period} %` : "–"}</td>
                      <td className="py-1.5 text-right">{s.pct_since_start} %</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        </>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------------------ outliers

function OutliersCard() {
  const [parameter, setParameter] = useState("pm25");
  const data = useApi(() => api.outliers(parameter), [parameter]);
  const d = data.data;
  const flags = (d?.flags ?? []).filter((f) => f !== "ok");
  const pct = (n: number, total: number) => (total ? (100 * n) / total : 0);
  return (
    <Card
      title="Outlier detection and cleaning"
      note="Every hourly value goes through automatic checks before use. Flagged hours are never deleted: the ones marked “removed” are left out of the AQI and the models; the others stay in, as they may be real."
      controls={
        <Segmented label="Pollutant" value={parameter} onChange={setParameter}
          options={PARAMETERS.map(([k, v]) => [k, v] as [string, string])} />
      }
    >
      {data.error && <p className="text-sm text-amber-800 dark:text-amber-300">{tr("ex.noData")}</p>}
      {d && (
        <>
          <dl className="mb-4 grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
            {flags.map((f) => (
              <div key={f} className="flex gap-2">
                <dt className="shrink-0 font-semibold">{f.replace(/_/g, " ")}</dt>
                <dd className="text-neutral-600 dark:text-neutral-400">
                  {d.descriptions[f]} <span className={d.invalid.includes(f) ? "font-semibold text-red-700 dark:text-red-400" : "text-neutral-500"}>({d.invalid.includes(f) ? "removed" : "kept"})</span>
                </dd>
              </div>
            ))}
          </dl>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[36rem] text-sm">
              <thead>
                <tr className="border-b border-neutral-200 text-left text-xs text-neutral-500 dark:border-neutral-700 dark:text-neutral-400">
                  <th className="py-1.5 pr-2 font-medium">{tr("ex.station")}</th>
                  <th className="py-1.5 pr-2 text-right font-medium">{tr("ex.hours")}</th>
                  {flags.map((f) => <th key={f} className="py-1.5 pr-2 text-right font-medium">{f.replace(/_/g, " ")}</th>)}
                </tr>
              </thead>
              <tbody className="tabular-nums">
                {[...d.stations].sort((a, b) => `${a.city}${a.station}`.localeCompare(`${b.city}${b.station}`)).map((s) => (
                  <tr key={s.id} className="border-b border-neutral-100 last:border-0 dark:border-neutral-800">
                    <td className="py-1.5 pr-2">{s.city} · {s.station}</td>
                    <td className="py-1.5 pr-2 text-right">{s.hours.toLocaleString("en-IN")}</td>
                    {flags.map((f) => {
                      const n = s.counts[f] ?? 0;
                      const p = pct(n, s.hours);
                      return (
                        <td key={f} className="py-1.5 pr-2 text-right" title={`${n.toLocaleString("en-IN")} hours`}>
                          <span className="inline-flex items-center justify-end gap-1.5">
                            <span className="inline-block h-1.5 rounded-full bg-[var(--series-2)]" style={{ width: `${Math.min(40, p * 4)}px` }} aria-hidden="true" />
                            {n ? `${p < 0.1 ? "<0.1" : p.toFixed(1)} %` : "–"}
                          </span>
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </Card>
  );
}

export default function ExplorePage() {
  return (
    <div className="mx-auto max-w-6xl space-y-6 px-4 py-8">
      <header>
        <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">{tr("ex.title")}</h1>
        {currentLang() === "te" && <p className="mt-1 text-xs text-neutral-500">{tr("page.englishOnly")}</p>}
        <p className="mt-2 max-w-3xl text-neutral-700 dark:text-neutral-300">
          The station data behind the map: CPCB/APPCB stations, merged and cleaned hour by hour.
        </p>
      </header>
      <Trends />
      <CompletenessCard />
      <OutliersCard />
    </div>
  );
}
