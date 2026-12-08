import type { TripMode } from "../api/types";
import { useT, type Key } from "../i18n";
import { CATEGORIES, type CategoryName } from "../lib/aqi";
import Info from "./Info";

interface Props {
  category: CategoryName;
  /** What the level is for, already in words ("For this station's AQI: Moderate."). */
  basis: string;
  /** Route results: a line for the travel mode. */
  mode?: TripMode;
  compact?: boolean;
}

// Our advice for sensitive groups and for everyone, and the "general guidance, not medical
// advice" label; CPCB's possible health impact and the sources behind ⓘ.
export default function HealthAdvice({ category, basis, mode, compact = false }: Props) {
  const t = useT();
  const c = CATEGORIES.find((x) => x.name === category)!;
  const modeKey: Key | null =
    mode === "car" ? "health.mode.car" : mode === "bus" ? "health.mode.bus" : mode ? "health.mode.open" : null;
  return (
    <section
      aria-label={t("health.title")}
      className={`rounded-xl border border-neutral-200 bg-white text-neutral-800 dark:border-neutral-700 dark:bg-neutral-900 dark:text-neutral-100 ${compact ? "p-2.5 text-xs" : "p-4 text-sm"}`}
    >
      <div className="flex flex-wrap items-center gap-x-2">
        <span className="size-3 shrink-0 rounded-full ring-1 ring-black/30" style={{ backgroundColor: c.color }} aria-hidden="true" />
        <h3 className="font-semibold">{t("health.title")}</h3>
        <Info label={t("health.title")}>
          <span className="font-semibold">{t("health.impact")}:</span> {t(`impact.${category}` as Key)}{" "}
          {t("health.sensitiveWho")} {t("health.source")}
        </Info>
        <span className="ml-auto text-[11px] font-medium text-neutral-600 dark:text-neutral-400">{t("health.disclaimer")}</span>
      </div>
      <p className="mt-1 text-neutral-600 dark:text-neutral-400">{basis}</p>
      <ul className="mt-1.5 space-y-1">
        <li>
          <span className="font-semibold">{t("health.sensitiveShort")}:</span> {t(`health.s.${category}` as Key)}
        </li>
        <li>
          <span className="font-semibold">{t("health.everyone")}:</span> {t(`health.e.${category}` as Key)}
        </li>
        {modeKey && <li>{t(modeKey)}</li>}
      </ul>
    </section>
  );
}
