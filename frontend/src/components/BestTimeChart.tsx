import { useId, useState } from "react";
import type { BestTimes, RouteKind } from "../api/types";
import { tr } from "../i18n";
import { clockIST } from "../lib/trip";

const W = 320;
const PLOT_H = 64;
const TOP = 14; // room for the "best" label
const AXIS_H = 16;
const GAP = 2; // surface gap between bars

// Emphasis form: every departure time in grey, the best one in the accent blue. Checked
// with the dataviz palette validator on the panel's white: colour-blind separation and
// contrast >= 3:1 both pass. Map panels stay light in the dark theme, so no dark variants.
const GREY = "#898781";
const ACCENT = "#1c5cab";

/** "21 % less than now" / "8 % more than now" / "same as now". */
function vsNow(value: number, now: number): string {
  const pct = now > 0 ? 100 * (1 - value / now) : 0;
  if (Math.abs(pct) < 0.5) return tr("chart.vsSame");
  return tr(pct > 0 ? "chart.vsLess" : "chart.vsMore", { p: Math.round(Math.abs(pct)) });
}

interface Props {
  data: BestTimes;
  kind: RouteKind;
}

// Pollution breathed on the trip for each departure time over the next hours (one bar per
// time), the lowest highlighted. Hover or focus (arrow keys) shows a time's value; the same
// values are in the table below the chart.
export default function BestTimeChart({ data, kind }: Props) {
  const id = useId();
  const values = data.options.map((o) => o[kind]);
  const n = values.length;
  const best = data.best.find((b) => b.kind === kind)!;
  const bestIndex = data.options.findIndex((o) => o.depart_utc === best.depart_utc);
  const max = Math.max(...values) * 1.05 || 1;
  const slot = W / n;
  const bar = Math.min(24, Math.max(1, slot - GAP));
  const [active, setActive] = useState<number | null>(null);
  const y = (v: number) => TOP + PLOT_H * (1 - v / max);
  const x = (i: number) => i * slot + (slot - bar) / 2;
  const r = Math.min(4, bar / 2);
  const ticks = data.options
    .map((o, i) => ({ i, t: clockIST(o.depart_utc) }))
    .filter(({ t }) => t.endsWith(":00") && Number(t.slice(0, 2)) % 6 === 0);
  const shown = active ?? null;

  return (
    <figure className="mt-1">
      <div className="relative">
        <svg
          viewBox={`0 0 ${W} ${TOP + PLOT_H + AXIS_H}`}
          className="block w-full overflow-visible outline-none focus-visible:ring-2 focus-visible:ring-blue-600"
          role="img"
          aria-label={tr("chart.aria", { h: Math.round(((n - 1) * data.step_minutes) / 60), best: clockIST(best.depart_utc) })}
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
            e.preventDefault();
            setActive((a) => Math.max(0, Math.min(n - 1, (a ?? bestIndex) + (e.key === "ArrowRight" ? 1 : -1))));
          }}
          onBlur={() => setActive(null)}
          onPointerLeave={() => setActive(null)}
        >
          <line x1={0} x2={W} y1={TOP + PLOT_H} y2={TOP + PLOT_H} stroke="#c3c2b7" strokeWidth={1} />
          {values.map((v, i) => {
            const top = y(v);
            const h = TOP + PLOT_H - top;
            const isBest = i === bestIndex;
            return (
              <g key={i}>
                <path
                  d={`M${x(i)},${TOP + PLOT_H} V${top + r} Q${x(i)},${top} ${x(i) + r},${top} H${x(i) + bar - r} Q${x(i) + bar},${top} ${x(i) + bar},${top + r} V${TOP + PLOT_H} Z`}
                  fill={isBest ? ACCENT : GREY}
                  opacity={active != null && active !== i ? 0.55 : 1}
                  style={{ display: h > 0 ? undefined : "none" }}
                />
                {/* Hit target: the whole slot, taller than the bar. */}
                <rect x={i * slot} y={0} width={slot} height={TOP + PLOT_H} fill="transparent" onPointerEnter={() => setActive(i)} />
              </g>
            );
          })}
          {bestIndex >= 0 && (
            <text x={Math.min(W - 2, Math.max(2, x(bestIndex) + bar / 2))} y={y(values[bestIndex]) - 4} textAnchor="middle"
              className="fill-neutral-900 text-[10px] font-semibold">
              {tr("chart.best", { t: clockIST(best.depart_utc) })}
            </text>
          )}
          <text x={0} y={TOP + PLOT_H + 12} className="fill-neutral-600 text-[10px]">{tr("chart.now")}</text>
          {ticks.filter(({ i }) => i > 2).map(({ i, t }) => (
            <text key={i} x={i * slot + slot / 2} y={TOP + PLOT_H + 12} textAnchor="middle" className="fill-neutral-600 text-[10px] tabular-nums">
              {t}
            </text>
          ))}
        </svg>
        {shown != null && (
          <div
            role="status"
            className="pointer-events-none absolute -top-1 z-10 -translate-x-1/2 -translate-y-full whitespace-nowrap rounded-md bg-neutral-900 px-2 py-1 text-[11px] text-white shadow"
            style={{ left: `${Math.min(85, Math.max(15, (100 * (shown + 0.5)) / n))}%` }}
          >
            <strong>{vsNow(values[shown], values[0])}</strong> · {tr("chart.leaveAt", { t: clockIST(data.options[shown].depart_utc) })}
          </div>
        )}
      </div>
      <figcaption className="sr-only">{tr("chart.caption")}</figcaption>
      <details className="mt-1 text-[11px] text-neutral-600">
        <summary className="cursor-pointer select-none">{tr("chart.table")}</summary>
        <div className="mt-1 max-h-40 overflow-y-auto">
          <table className="w-full tabular-nums" aria-describedby={id}>
            <caption id={id} className="sr-only">{tr("chart.tableCaption")}</caption>
            <thead>
              <tr className="text-left">
                <th className="font-semibold">{tr("chart.leave")}</th>
                <th className="font-semibold">{tr("chart.compared")}</th>
                <th className="font-semibold">{tr("chart.forecastUsed")}</th>
              </tr>
            </thead>
            <tbody>
              {data.options.map((o, i) => (
                <tr key={o.depart_utc} className={i === bestIndex ? "font-semibold text-neutral-900" : ""}>
                  <td>{clockIST(o.depart_utc)}</td>
                  <td>{i === 0 ? tr("chart.now") : vsNow(values[i], values[0])}</td>
                  <td>{Math.round(100 * o.forecast_share)} %</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </figure>
  );
}

