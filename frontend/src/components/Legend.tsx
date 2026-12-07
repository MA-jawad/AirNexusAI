import { useState } from "react";
import { catName, useT } from "../i18n";
import { CATEGORIES, NO_DATA } from "../lib/aqi";
import Info from "./Info";

// Compact colour strip with the AQI ranges; tap to see the category names (details behind ⓘ).
// PM2.5 (µg/m³) at the top of each category, as a 24-h sub-index (forecast view).
const PM25_RANGES = ["0–30", "31–60", "61–90", "91–120", "121–250", "250+"];

export default function Legend({ mode = "aqi" }: { mode?: "aqi" | "pm25" }) {
  const pm25 = mode === "pm25";
  const [open, setOpen] = useState(false);
  const t = useT();
  const what = pm25 ? "PM2.5" : "AQI";
  return (
    <section aria-label={t("legend.aria")} className="pointer-events-auto rounded-xl bg-white/95 px-2 shadow">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex min-h-11 w-full items-center gap-2 text-left"
      >
        <span className="text-xs font-semibold text-neutral-800">{pm25 ? "PM2.5" : "AQI"}</span>
        <span className="flex flex-1 gap-0.5" aria-hidden="true">
          {CATEGORIES.map((c, i) => (
            <span
              key={c.name}
              className="flex h-5 flex-1 items-center justify-center rounded-sm text-[10px] font-semibold tabular-nums"
              style={{ backgroundColor: c.color, color: c.ink }}
            >
              {pm25 ? PM25_RANGES[i] : c.range}
            </span>
          ))}
        </span>
        <span className="text-xs text-neutral-500" aria-hidden="true">
          {open ? "▲" : "▼"}
        </span>
        <span className="sr-only">{open ? t("legend.hide", { what }) : t("legend.show", { what })}</span>
      </button>
      {open && (
        <div className="flex items-start gap-2 pb-2 pt-0.5">
          <ul className="grid flex-1 grid-cols-2 gap-x-2 gap-y-1 text-xs">
            {CATEGORIES.map((c) => (
              <li key={c.name} className="flex items-center gap-1.5">
                <span className="size-3 shrink-0 rounded-full ring-1 ring-black/40" style={{ backgroundColor: c.color }} />
                <span className="font-semibold text-neutral-900">{catName(c.name)}</span>
              </li>
            ))}
            <li className="flex items-center gap-1.5">
              <span className="size-3 shrink-0 rounded-full ring-1" style={{ backgroundColor: NO_DATA.color, ["--tw-ring-color" as string]: NO_DATA.line }} />
              <span className="font-semibold text-neutral-900">{t("cat.noData")}</span>
            </li>
          </ul>
          <Info label={t("legend.aria")}>
            {t("legend.note")} {pm25 && t("legend.pm25Note")} {t("cat.noDataNote")}. {t("legend.tapStation")}
          </Info>
        </div>
      )}
    </section>
  );
}
