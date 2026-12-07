import { useEffect, useState } from "react";
import { api } from "../api/client";
import { useSavedDataTime } from "../api/savedData";
import { useApi } from "../hooks/useApi";
import { useLang, useT } from "../i18n";
import { ago, formatIST } from "../lib/time";

const DELAYED_AFTER_HOURS = 3;
const REFRESH_MS = 5 * 60_000; // ask the server again (new data arrives once an hour)
const CLOCK_MS = 60_000; // recompute the age, so an open page turns into the warning by itself

function WarningIcon() {
  return (
    <svg viewBox="0 0 24 24" className="mt-px size-4 shrink-0" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
      <path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z" />
      <path d="M12 9v4M12 17h.01" />
    </svg>
  );
}

// Data freshness, on every page (a strip under the navigation bar), so no page looks fresher
// than its data:
// - server unreachable and nothing saved: says so;
// - offline or server down (the service worker answered from its saved copy): says so, with
//   both the time it was saved and the time of the newest reading in it;
// - newest reading more than 3 h old (or the server says the feed is delayed): a warning;
// - otherwise one small "Latest data" line.
// The age is computed here from the device clock, not taken from a (possibly saved) answer.
// The status is fetched again every 5 minutes and whenever the tab comes back into view.
export default function StatusBanner() {
  const [refresh, setRefresh] = useState(0);
  const [, setClock] = useState(0);
  useEffect(() => {
    const again = () => setRefresh((n) => n + 1);
    const onShow = () => {
      if (document.visibilityState === "visible") again();
    };
    const timers = [setInterval(again, REFRESH_MS), setInterval(() => setClock((n) => n + 1), CLOCK_MS)];
    document.addEventListener("visibilitychange", onShow);
    return () => {
      timers.forEach(clearInterval);
      document.removeEventListener("visibilitychange", onShow);
    };
  }, []);
  const { data, error } = useApi(() => api.status(), [refresh]);
  const t = useT();
  useLang(); // dates below follow the language too
  const savedAt = useSavedDataTime();
  const row = "mx-auto flex max-w-6xl gap-1.5 px-3 py-1 text-xs leading-snug sm:px-4";

  if (error && !data) {
    return (
      <div role="alert" className="border-t border-red-300 bg-red-50 text-red-900 dark:border-red-800 dark:bg-red-950 dark:text-red-100">
        <p className={`${row} items-start`}>
          <WarningIcon />
          <span>{t("status.down")}</span>
        </p>
      </div>
    );
  }
  if (!data) {
    // Loading: keep the strip's height, so the page doesn't jump when it appears.
    return (
      <div className="border-t border-neutral-200 dark:border-neutral-800" aria-hidden="true">
        <p className={row}>&nbsp;</p>
      </div>
    );
  }
  if (!data.latest_data_utc) {
    return (
      <div className="border-t border-neutral-200 text-neutral-700 dark:border-neutral-800 dark:text-neutral-300">
        <p className={row}>{t("status.noData")}</p>
      </div>
    );
  }
  const when = formatIST(data.latest_data_utc);
  const ageHours = (Date.now() - Date.parse(data.latest_data_utc)) / 3_600_000;

  if (savedAt !== null) {
    return (
      <div role="status" className="border-t border-slate-300 bg-slate-100 text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100">
        <p className={`${row} items-start`}>
          <WarningIcon />
          <span>
            <strong>{t("status.offline")}</strong>{" "}
            {savedAt ? t("status.saved", { when: formatIST(savedAt) }) : t("status.savedEarlier")}{" "}
            {t("status.latestIn", { when, ago: ago(ageHours) })}
          </span>
        </p>
      </div>
    );
  }
  if (!data.feed_delayed && ageHours <= DELAYED_AFTER_HOURS) {
    return (
      <div className="border-t border-neutral-200 text-neutral-700 dark:border-neutral-800 dark:text-neutral-300">
        <p className={`${row} items-center`}>
          <span className="size-2 shrink-0 rounded-full bg-green-600" aria-hidden="true" />
          <span>
            {t("status.latest")} <strong className="font-semibold">{when} IST</strong>
            <span className="text-neutral-500 dark:text-neutral-400"> · {t("status.hourly")}</span>
          </span>
        </p>
      </div>
    );
  }
  return (
    <div role="status" className="border-t border-amber-300 bg-amber-50 text-amber-950 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100">
      <p className={`${row} items-start`}>
        <WarningIcon />
        <span>
          <strong>{t("status.paused")}</strong> {t("status.latest")} <strong>{when} IST</strong> ({ago(ageHours)}).
          <span className="hidden sm:inline"> {t("status.lastShown")}</span>
          {data.notice && <> {data.notice}</>}
        </span>
      </p>
    </div>
  );
}
