import { forwardRef, useEffect, useRef, useState } from "react";
import { useT } from "../i18n";
import type { AqiFrames } from "../api/types";
import { addHours, formatIST, istDate, sameHour, untilOf } from "../lib/time";

const PLAY_MS = 600; // one hour per step while playing
// A picked date opens at the hour 15:00-16:00 IST: the 24-h AQI up to 4 PM, like CPCB's bulletin.
const PICKED_HOUR_IST = "15:00:00+05:30";

interface Props {
  frames: AqiFrames | undefined;
  loading: boolean;
  /** Selected hour (UTC label of an IST clock hour), or null for the latest data. */
  time: string | null;
  /** Newest hour with an AQI anywhere (the end of "latest"). */
  reference: string | null;
  /** First IST day with data, YYYY-MM-DD. */
  firstDay: string;
  onTime: (time: string | null) => void;
  /** End of the 7-day window to load (null = the latest window). */
  onWindow: (end: string | null) => void;
  /** Hidden (kept mounted), e.g. while the route planner is open. */
  hidden?: boolean;
}

/** Time slider over a 7-day window of hourly AQI, with play, ±1 h and a date picker. */
const TimeBar = forwardRef<HTMLDivElement, Props>(function TimeBar(
  { frames, loading, time, reference, firstDay, onTime, onWindow, hidden = false },
  ref,
) {
  const [playing, setPlaying] = useState(false);
  const t = useT();
  const times = frames?.times_utc ?? [];
  const last = times.length - 1;
  const current = time ?? reference;
  const index = time == null ? last : times.findIndex((t) => sameHour(t, time));

  // Keep a window around `t` (it ends 3.5 days later, but never after the newest data).
  const showWindowFor = (t: string) => {
    if (!reference) return;
    const end = Math.min(Date.parse(addHours(t, 84)), Date.parse(reference));
    onWindow(new Date(end).toISOString());
  };
  const inWindow = (t: string) => times.length > 0 && Date.parse(times[0]) <= Date.parse(t) && Date.parse(t) <= Date.parse(times[last]);

  const goTo = (t: string) => {
    if (!reference) return;
    const clamped = Math.max(Date.parse(`${firstDay}T00:00:00+05:30`), Math.min(Date.parse(t), Date.parse(reference)));
    const next = new Date(clamped).toISOString();
    if (!inWindow(next)) showWindowFor(next);
    onTime(next);
  };
  const step = (hours: number) => current && goTo(addHours(current, hours));
  const latest = () => {
    setPlaying(false);
    onTime(null);
    onWindow(null);
  };

  // Play: one hour forward per tick within the loaded window; stops at its end.
  const indexRef = useRef(index);
  indexRef.current = index;
  useEffect(() => {
    if (!playing) return;
    const id = window.setInterval(() => {
      const i = indexRef.current;
      if (i < 0 || i >= last) {
        setPlaying(false);
        return;
      }
      onTime(times[i + 1]);
    }, PLAY_MS);
    return () => window.clearInterval(id);
  }, [playing, last, times, onTime]);
  const togglePlay = () => {
    if (!playing && (index < 0 || index >= last) && times.length) onTime(times[0]);
    setPlaying((p) => !p);
  };

  const until = current ? untilOf(current) : null;
  const button = "flex size-11 shrink-0 items-center justify-center rounded-full text-sm font-semibold text-neutral-800 hover:bg-neutral-100 disabled:opacity-40";

  return (
    <div
      ref={ref}
      className={`${hidden ? "hidden " : ""}pointer-events-auto absolute inset-x-0 bottom-0 z-20 bg-white pl-[max(0.75rem,env(safe-area-inset-left))] pr-[max(0.75rem,env(safe-area-inset-right))] pb-[max(0.5rem,env(safe-area-inset-bottom))] pt-1.5 shadow-[0_-2px_10px_rgba(0,0,0,0.12)] sm:inset-x-auto sm:bottom-3 sm:left-[25.5rem] sm:right-3 sm:max-w-3xl sm:rounded-2xl sm:px-3 sm:pb-1.5 sm:shadow-lg`}
    >
      <div className="flex min-h-11 items-center gap-2 whitespace-nowrap text-sm">
        <span className="hidden text-xs text-neutral-500 sm:inline">{t("bar.aqiAt")}</span>
        {until && (
          <>
            <input
              type="date"
              aria-label={t("bar.goToDate")}
              className="min-h-11 w-36 min-w-0 rounded-md border border-neutral-300 bg-white px-1.5 text-sm text-neutral-900"
              min={firstDay}
              max={reference ? istDate(untilOf(reference)) : undefined}
              value={istDate(until)}
              onChange={(e) => {
                if (!e.target.value) return;
                setPlaying(false);
                goTo(`${e.target.value}T${PICKED_HOUR_IST}`);
              }}
            />
            <span className="font-semibold tabular-nums text-neutral-900">
              {formatIST(until, "time")} IST
            </span>
          </>
        )}
        <span className="flex-1" />
        {time == null ? (
          <span className="rounded-full bg-neutral-100 px-2.5 py-1 text-xs font-semibold text-neutral-700">{t("bar.latest")}</span>
        ) : (
          <>
            <span className="rounded-full bg-amber-100 px-2 py-1 text-xs font-semibold text-amber-900">{t("bar.past")}</span>
            <button type="button" onClick={latest} className="min-h-11 rounded-full px-2 text-xs font-semibold text-blue-700 hover:bg-blue-50" aria-label={t("bar.backLatest")}>
              Latest
            </button>
          </>
        )}
      </div>
      <div className="flex items-center gap-1">
        <button type="button" className={button} onClick={() => step(-1)} aria-label={t("bar.earlier")} disabled={!current}>
          −1h
        </button>
        <button type="button" className={button} onClick={togglePlay} aria-label={playing ? t("bar.pause") : t("bar.play")} disabled={!times.length}>
          <svg viewBox="0 0 16 16" className="size-4" fill="currentColor" aria-hidden="true">
            {playing ? <path d="M4 3h3v10H4zM9 3h3v10H9z" /> : <path d="M4 2.5v11l9.5-5.5z" />}
          </svg>
        </button>
        <div className={`min-w-0 flex-1 ${loading ? "opacity-50" : ""}`}>
          <input
            type="range"
            aria-label={t("bar.time")}
            aria-valuetext={until ? `${formatIST(until)} IST` : undefined}
            className="h-11 w-full cursor-pointer accent-neutral-900"
            min={0}
            max={Math.max(last, 0)}
            value={Math.max(index, 0)}
            disabled={!times.length}
            onChange={(e) => {
              setPlaying(false);
              onTime(times[Number(e.target.value)]);
            }}
          />
          {times.length > 0 && (
            <div className="-mt-2 flex justify-between text-[10px] text-neutral-500">
              <span>{formatIST(untilOf(times[0]), "day")}</span>
              <span>{formatIST(untilOf(times[last]), "day")}</span>
            </div>
          )}
        </div>
        <button
          type="button"
          className={button}
          onClick={() => step(1)}
          aria-label={t("bar.later")}
          disabled={!current || (reference != null && Date.parse(current) >= Date.parse(reference))}
        >
          +1h
        </button>
      </div>
    </div>
  );
});

export default TimeBar;
