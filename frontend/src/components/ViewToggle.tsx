import type { ForecastSet } from "../api/types";
import { useT } from "../i18n";
import { formatIST } from "../lib/time";

export type View = "current" | 6 | 12 | 24;
export const VIEWS: { view: View; label: string }[] = [
  { view: "current", label: "Current" },
  { view: 6, label: "6 h" },
  { view: 12, label: "12 h" },
  { view: 24, label: "24 h" },
];

/** ?view=12 -> 12; anything else -> "current". */
export function viewFromUrl(): View {
  const v = Number(new URLSearchParams(window.location.search).get("view"));
  return v === 6 || v === 12 || v === 24 ? v : "current";
}

interface Props {
  view: View;
  onView: (v: View) => void;
  forecast: ForecastSet | undefined;
  loading: boolean;
  error: string | undefined;
}

// "View: Current | 6 h | 12 h | 24 h": the current AQI, or the PM2.5 forecast with wind.
export default function ViewToggle({ view, onView, forecast, loading, error }: Props) {
  const t = useT();
  let note: string | null = null;
  if (view !== "current") {
    if (error) note = t("view.unavailable");
    else if (!forecast || loading) note = t("view.loading");
    else
      note = t("view.note", {
        from: formatIST(forecast.valid_utc, "dayTime"),
        to: formatIST(forecast.valid_until_utc, "time"),
        h: forecast.horizon_h,
        data: formatIST(forecast.data_until_utc, "dayTime"),
      });
  }
  return (
    <section aria-label={t("view.label")} className="pointer-events-auto rounded-xl bg-white/95 px-2 py-1.5 shadow">
      <div className="flex items-center gap-2">
        <span className="text-xs font-semibold text-neutral-800">{t("view.label")}</span>
        <div className="inline-flex items-center rounded-lg bg-neutral-100 p-0.5" role="group" aria-label={t("view.group")}>
          {VIEWS.map((v) => (
            <span key={v.label} className="inline-flex items-center">
              {v.view === 6 && <span className="px-1.5 text-[11px] text-neutral-500">{t("view.forecast")}</span>}
              <button
                type="button"
                aria-pressed={view === v.view}
                aria-label={v.view === "current" ? t("view.current") : t("view.ahead", { h: v.view })}
                onClick={() => onView(v.view)}
                className={`min-h-9 whitespace-nowrap rounded-md px-2.5 text-xs font-semibold ${view === v.view ? "bg-white text-neutral-900 shadow" : "text-neutral-600"}`}
              >
                {v.view === "current" ? t("view.current") : t("time.h", { h: v.view })}
              </button>
            </span>
          ))}
        </div>
      </div>
      {note && <p className="px-0.5 pt-1 text-[11px] leading-snug text-neutral-600">{note}</p>}
    </section>
  );
}
