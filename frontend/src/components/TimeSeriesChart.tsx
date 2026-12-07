import { useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { formatIST } from "../lib/time";

// One hourly series on one axis (never two scales on one plot). Optional background bands
// (AQI categories) as light washes. A crosshair snaps to the nearest hour under the pointer,
// finger or arrow keys; the readout above the plot shows that hour (or the latest one).

const HOUR_MS = 3_600_000;
const PLOT_H = 170;
const AXIS_H = 22;
const M = { left: 36, right: 10, top: 8 };
const LINE = "#2a78d6";
const GRID = "#e5e7eb";
const MUTED = "#6b7280";

export interface Band {
  from: number;
  to: number;
  color: string;
}

interface Props {
  times: string[]; // hour labels (UTC starts of IST clock hours); shown as the hour's end in IST
  values: (number | null)[];
  label: string; // "AQI", "PM2.5", ...
  unit: string; // "" for AQI
  bands?: Band[];
  describe?: (v: number) => string; // extra words for the readout, e.g. the category
  digits?: number;
  /** Hour picked on the time slider: marked with a line, and shown when not hovering. */
  markIndex?: number;
}

/** Smallest clean step (1, 2, 2.5, 5 x 10^k) that covers `max` with at most 5 steps. */
function niceStep(max: number): number {
  const p = 10 ** Math.floor(Math.log10(max / 5));
  for (const m of [1, 2, 2.5, 5, 10, 20]) if (Math.ceil(max / (m * p)) <= 5) return m * p;
  return 20 * p;
}

export default function TimeSeriesChart({ times, values, label, unit, bands, describe, digits = 0, markIndex }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(320);
  const [hover, setHover] = useState<number | null>(null);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const n = times.length;
  const ends = useMemo(() => times.map((t) => new Date(Date.parse(t) + HOUR_MS).toISOString()), [times]);
  const present = values.filter((v): v is number => v != null);
  const max = present.length ? Math.max(...present) : 0;
  const top = Math.max(max * 1.05, 1);
  const step = niceStep(top);
  const yMax = step * Math.ceil(top / step);
  const plotW = Math.max(width - M.left - M.right, 10);
  const x = (i: number) => M.left + (n <= 1 ? 0 : (i / (n - 1)) * plotW);
  const y = (v: number) => M.top + PLOT_H - (Math.min(v, yMax) / yMax) * PLOT_H;

  // Line with gaps where hours are missing; lone hours get a small dot so they still show.
  let path = "";
  const lone: number[] = [];
  values.forEach((v, i) => {
    if (v == null) return;
    const before = i > 0 && values[i - 1] != null;
    const after = i < n - 1 && values[i + 1] != null;
    path += `${before ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
    if (!before && !after) lone.push(i);
  });

  const yTicks: number[] = [];
  for (let v = 0; v <= yMax + 1e-9; v += step) yTicks.push(v);

  // Day ticks at the first hour of each IST day, thinned so labels never collide.
  const xTicks: number[] = [];
  ends.forEach((t, i) => {
    const istHour = new Date(Date.parse(t) + 5.5 * HOUR_MS).getUTCHours();
    if (istHour === 0 && (xTicks.length === 0 || x(i) - x(xTicks[xTicks.length - 1]) >= 48)) xTicks.push(i);
  });

  let latest = n - 1;
  while (latest >= 0 && values[latest] == null) latest--;
  const shown = hover ?? markIndex ?? (latest >= 0 ? latest : null);
  const shownValue = shown != null ? values[shown] : null;
  const fmt = (v: number) => v.toLocaleString("en-IN", { maximumFractionDigits: digits, minimumFractionDigits: digits });
  const fmtTick = (v: number) => v.toLocaleString("en-IN", { maximumFractionDigits: step < 1 ? 2 : 0 });

  const indexAt = (e: PointerEvent<SVGRectElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const i = Math.round(((e.clientX - rect.left) / rect.width) * (n - 1));
    return Math.max(0, Math.min(n - 1, i));
  };
  const onKey = (e: KeyboardEvent) => {
    const from = hover ?? latest;
    if (e.key === "ArrowLeft") setHover(Math.max(0, from - 1));
    else if (e.key === "ArrowRight") setHover(Math.min(n - 1, from + 1));
    else if (e.key === "Escape") setHover(null);
    else return;
    e.preventDefault();
  };

  return (
    <div ref={box} className="w-full">
      <p className="min-h-5 text-sm" aria-live="polite">
        {shown == null ? (
          <span className="text-neutral-500">No data in this period</span>
        ) : (
          <>
            {shownValue != null ? (
              <span className="font-semibold text-neutral-900">
                {fmt(shownValue)} {unit}
              </span>
            ) : (
              <span className="text-neutral-500">no value</span>
            )}
            {shownValue != null && describe && <span className="text-neutral-700"> · {describe(shownValue)}</span>}
            <span className="text-neutral-500">
              {" "}
              — {hover != null ? "" : markIndex != null ? "selected, " : "latest, "}
              {formatIST(ends[shown], "dayTime")} IST
            </span>
          </>
        )}
      </p>
      <svg
        width={width}
        height={PLOT_H + M.top + AXIS_H}
        role="img"
        aria-label={`${label} per hour${n ? `, ${formatIST(ends[0], "day")} to ${formatIST(ends[n - 1], "day")}` : ""}`}
        tabIndex={0}
        onKeyDown={onKey}
        className="block outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
      >
        {bands?.map((b) =>
          b.from >= yMax ? null : (
            <rect key={b.from} x={M.left} width={plotW} y={y(Math.min(b.to, yMax))} height={y(b.from) - y(Math.min(b.to, yMax))} fill={b.color} opacity={0.16} />
          ),
        )}
        {yTicks.map((v) => (
          <g key={v}>
            <line x1={M.left} x2={M.left + plotW} y1={y(v)} y2={y(v)} stroke={GRID} strokeWidth={1} />
            <text x={M.left - 6} y={y(v)} dy="0.32em" textAnchor="end" fontSize={10} fill={MUTED} style={{ fontVariantNumeric: "tabular-nums" }}>
              {fmtTick(v)}
            </text>
          </g>
        ))}
        {xTicks.map((i) => (
          <text
            key={i}
            x={x(i)}
            y={M.top + PLOT_H + 15}
            textAnchor={x(i) > M.left + plotW - 22 ? "end" : x(i) < M.left + 22 ? "start" : "middle"}
            fontSize={10}
            fill={MUTED}
          >
            {formatIST(ends[i], "day")}
          </text>
        ))}
        <path d={path} fill="none" stroke={LINE} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
        {lone.map((i) => (
          <circle key={i} cx={x(i)} cy={y(values[i]!)} r={1.5} fill={LINE} />
        ))}
        {markIndex != null && (
          <g pointerEvents="none">
            <line x1={x(markIndex)} x2={x(markIndex)} y1={M.top} y2={M.top + PLOT_H} stroke="#111827" strokeOpacity={0.55} strokeWidth={1.5} />
            {values[markIndex] != null && <circle cx={x(markIndex)} cy={y(values[markIndex]!)} r={4} fill="#111827" stroke="#ffffff" strokeWidth={2} />}
          </g>
        )}
        {hover != null && (
          <g pointerEvents="none">
            <line x1={x(hover)} x2={x(hover)} y1={M.top} y2={M.top + PLOT_H} stroke="#111827" strokeWidth={1} />
            {values[hover] != null && <circle cx={x(hover)} cy={y(values[hover]!)} r={4} fill={LINE} stroke="#ffffff" strokeWidth={2} />}
          </g>
        )}
        <rect
          x={M.left}
          y={M.top}
          width={plotW}
          height={PLOT_H}
          fill="transparent"
          style={{ touchAction: "pan-y" }}
          onPointerMove={(e) => setHover(indexAt(e))}
          onPointerDown={(e) => setHover(indexAt(e))}
          onPointerLeave={() => setHover(null)}
        />
      </svg>
    </div>
  );
}
