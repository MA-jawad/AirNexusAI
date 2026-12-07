import type { CamsSet } from "../api/types";
import { useT } from "../i18n";
import { formatIST } from "../lib/time";
import Info from "./Info";

/** Older than this (hours), the station data is not "now": the CAMS model stands in. */
export const CAMS_AFTER_HOURS = 3;

/** True when the newest station reading is more than CAMS_AFTER_HOURS old. */
export function stationDataOld(latestUtc: string | null | undefined): boolean {
  return latestUtc != null && (Date.now() - Date.parse(latestUtc)) / 3_600_000 > CAMS_AFTER_HOURS;
}

const hour = (c: CamsSet) => `${formatIST(c.time_utc, "dayTime")}–${formatIST(c.until_utc, "dayTime").slice(-5)} IST`;

/** Map box: what the diamonds are, in one line; the hour and the correction behind ⓘ. */
export function CamsMapNote({ cams }: { cams: CamsSet }) {
  const t = useT();
  return (
    <div role="note" className="pointer-events-auto flex items-center gap-1 rounded-xl border border-violet-300 bg-violet-50 px-3 py-1 text-xs font-semibold leading-snug text-violet-950 shadow">
      <span aria-hidden="true">◆</span>
      <span className="min-w-0 flex-1">{t("cams.label")}</span>
      <Info label={t("cams.label")}>
        {t("cams.mapNote", { hour: hour(cams), corrected: cams.corrected ? t("cams.corrected") : "" })}
      </Info>
    </div>
  );
}
