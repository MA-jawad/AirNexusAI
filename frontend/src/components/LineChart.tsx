import { useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";

// Several series on ONE y-axis (never two scales), x = time in ms. Thin 2 px lines, gaps
// where values are missing, optional dashed series and point markers, reference lines
// (e.g. the CPCB 24-h limit). A crosshair snaps to the nearest x under the pointer, finger
// or arrow keys, and a tooltip lists every series there. A legend names the series when
// there are two or more. Colours come from CSS variables (index.css), so dark mode works.

export interface LineSeries {
  key: string;
  name: string;
  color: string; // CSS colour, e.g. "var(--series-1)"
  points: { x: number; y: number | null }[];
  dashed?: boolean;
  markers?: boolean;
}

interface Props {
  series: LineSeries[];
  unit: string;
  formatX: (x: number) => string; // axis ticks
  formatXLong?: (x: number) => string; // tooltip
  refLines?: { y: number; label: string }[];
  /** Which x values may carry a tick (e.g. midnight and noon); default: evenly spaced. */
  tickFilter?: (x: number) => boolean;
  /** Marked x (e.g. "now"), drawn as a vertical line with a label. */
  marker?: { x: number; label: string };
  height?: number;
  ariaLabel: string;
}

const M = { left: 40, right: 12, top: 22, bottom: 24 };

function niceStep(max: number): number {
  const p = 10 ** Math.floor(Math.log10(Math.max(max, 1) / 5));
  for (const m of [1, 2, 2.5, 5, 10, 20]) if (Math.ceil(max / (m * p)) <= 5) return m * p;
  return 20 * p;
}

export default function LineChart({ series, unit, formatX, formatXLong, refLines = [], tickFilter, marker, height = 260, ariaLabel }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(600);
  const [hover, setHover] = useState<number | null>(null); // index into xs
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setWidth(el.clientWidth));
    ro.observe(el);
    setWidth(el.clientWidth);
    return () => ro.disconnect();
  }, []);

  const xs = useMemo(() => [...new Set(series.flatMap((s) => s.points.map((p) => p.x)))].sort((a, b) => a - b), [series]);
  const lookup = useMemo(() => series.map((s) => new Map(s.points.map((p) => [p.x, p.y]))), [series]);
  const ys = series.flatMap((s) => s.points.map((p) => p.y).filter((y): y is number => y != null));
  const yMaxData = Math.max(1, ...ys, ...refLines.map((r) => r.y));
  const step = niceStep(yMaxData * 1.05);
  const yMax = Math.ceil((yMaxData * 1.05) / step) * step;
  const x0 = xs[0] ?? 0;
  const x1 = xs.length > 1 ? xs[xs.length - 1] : x0 + 1;
  const plotW = Math.max(10, width - M.left - M.right);
  const plotH = height - M.top - M.bottom;
  const sx = (x: number) => M.left + ((x - x0) / (x1 - x0 || 1)) * plotW;
  const sy = (y: number) => M.top + plotH - (y / yMax) * plotH;

  const paths = series.map((s) => {
    let d = "";
    let pen = false;
    for (const p of s.points) {
      if (p.y == null) {
        pen = false;
        continue;
      }
      d += `${pen ? "L" : "M"}${sx(p.x).toFixed(1)},${sy(p.y).toFixed(1)}`;
      pen = true;
    }
    return d;
  });

  const yTicks = Array.from({ length: Math.round(yMax / step) + 1 }, (_, i) => i * step);
  const nX = Math.max(2, Math.min(6, Math.floor(plotW / 110)));
  let xTicks = xs.length ? Array.from({ length: nX }, (_, i) => x0 + ((x1 - x0) * i) / (nX - 1)) : [];
  if (tickFilter) {
    const allowed = xs.filter(tickFilter);
    const every = Math.max(1, Math.ceil(allowed.length / nX));
    xTicks = allowed.filter((_, i) => i % every === 0);
  }

  const nearest = (px: number) => {
    if (!xs.length) return null;
    const x = x0 + ((px - M.left) / plotW) * (x1 - x0);
    let best = 0;
    for (let i = 1; i < xs.length; i++) if (Math.abs(xs[i] - x) < Math.abs(xs[best] - x)) best = i;
    return best;
  };
  const onMove = (e: PointerEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    setHover(nearest(e.clientX - r.left));
  };
  const onKey = (e: KeyboardEvent<SVGSVGElement>) => {
    if (!xs.length) return;
    if (e.key === "ArrowLeft") setHover((h) => Math.max(0, (h ?? xs.length) - 1));
    else if (e.key === "ArrowRight") setHover((h) => Math.min(xs.length - 1, (h ?? -1) + 1));
    else if (e.key === "Escape") setHover(null);
    else return;
    e.preventDefault();
  };

  const hx = hover != null ? xs[hover] : null;
  const rows = hx != null
    ? series.map((s, i) => ({ s, y: lookup[i].get(hx) })).filter((r) => r.y != null)
    : [];
  const tipLeft = hx != null ? sx(hx) : 0;

  return (
    <div ref={box} className="relative w-full">
      {series.length > 1 && (
        <ul className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-neutral-700 dark:text-neutral-300" aria-label="Legend">
          {series.map((s) => (
            <li key={s.key} className="flex items-center gap-1.5">
              <svg width="18" height="8" aria-hidden="true">
                <line x1="1" y1="4" x2="17" y2="4" stroke={s.color} strokeWidth="2" strokeLinecap="round" strokeDasharray={s.dashed ? "4 3" : undefined} />
              </svg>
              {s.name}
            </li>
          ))}
        </ul>
      )}
      <svg
        width={width}
        height={height}
        role="img"
        aria-label={ariaLabel}
        tabIndex={0}
        className="touch-pan-y outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
        onPointerMove={onMove}
        onPointerDown={onMove}
        onPointerLeave={() => setHover(null)}
        onKeyDown={onKey}
        onBlur={() => setHover(null)}
      >
        {yTicks.map((t) => (
          <g key={t}>
            <line x1={M.left} x2={M.left + plotW} y1={sy(t)} y2={sy(t)} stroke="var(--chart-grid)" />
            <text x={M.left - 6} y={sy(t)} dy="0.32em" textAnchor="end" fontSize="11" fill="var(--chart-muted)">
              {t}
            </text>
          </g>
        ))}
        <text x={4} y={2} fontSize="10" fill="var(--chart-muted)" dominantBaseline="hanging">{unit}</text>
        {xTicks.map((t, i) => (
          <text key={i} x={sx(t)} y={height - 6} fontSize="11" fill="var(--chart-muted)"
            textAnchor={tickFilter ? "middle" : i === 0 ? "start" : i === xTicks.length - 1 ? "end" : "middle"}>
            {formatX(t)}
          </text>
        ))}
        {refLines.map((r) => (
          <g key={r.label}>
            <line x1={M.left} x2={M.left + plotW} y1={sy(r.y)} y2={sy(r.y)} stroke="var(--chart-ref)" strokeDasharray="2 4" />
            <text x={M.left + plotW - 2} y={sy(r.y) - 4} fontSize="10" textAnchor="end" fill="var(--chart-text)">{r.label}</text>
          </g>
        ))}
        {marker && marker.x >= x0 && marker.x <= x1 && (
          <g>
            <line x1={sx(marker.x)} x2={sx(marker.x)} y1={M.top} y2={M.top + plotH} stroke="var(--chart-ref)" />
            <text x={sx(marker.x) + 4} y={M.top + 10} fontSize="10" fill="var(--chart-text)">{marker.label}</text>
          </g>
        )}
        {series.map((s, i) => (
          <path key={s.key} d={paths[i]} fill="none" stroke={s.color} strokeWidth="2" strokeLinejoin="round"
            strokeLinecap="round" strokeDasharray={s.dashed ? "5 4" : undefined} />
        ))}
        {series.map((s) =>
          s.markers
            ? s.points.filter((p) => p.y != null).map((p) => (
                <circle key={`${s.key}-${p.x}`} cx={sx(p.x)} cy={sy(p.y!)} r="4.5" fill={s.color} stroke="var(--chart-surface, #fff)" strokeWidth="2" />
              ))
            : null,
        )}
        {hx != null && (
          <g pointerEvents="none">
            <line x1={sx(hx)} x2={sx(hx)} y1={M.top} y2={M.top + plotH} stroke="var(--chart-text)" strokeOpacity="0.5" />
            {rows.map(({ s, y }) => (
              <circle key={s.key} cx={sx(hx)} cy={sy(y!)} r="4" fill={s.color} stroke="var(--chart-surface, #fff)" strokeWidth="2" />
            ))}
          </g>
        )}
      </svg>
      {hx != null && rows.length > 0 && (
        <div
          role="status"
          className="pointer-events-none absolute z-10 min-w-36 rounded-lg border border-neutral-200 bg-white px-2.5 py-1.5 text-xs shadow-md dark:border-neutral-700 dark:bg-neutral-800"
          style={{
            top: (series.length > 1 ? 28 : 0) + 4,
            left: tipLeft > width / 2 ? undefined : tipLeft + 10,
            right: tipLeft > width / 2 ? width - tipLeft + 10 : undefined,
          }}
        >
          <div className="mb-0.5 font-semibold">{(formatXLong ?? formatX)(hx)}</div>
          {rows.map(({ s, y }) => (
            <div key={s.key} className="flex items-center gap-1.5">
              <span className="inline-block size-2 rounded-full" style={{ background: s.color }} aria-hidden="true" />
              <span className="text-neutral-600 dark:text-neutral-300">{s.name}</span>
              <span className="ml-auto pl-2 font-medium tabular-nums">{Math.round(y!)} {unit}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
