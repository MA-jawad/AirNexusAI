import { useEffect, useRef, useState, type Ref } from "react";
import { ApiError } from "../api/client";
import type { BestTimes, RouteKind, Station, TripPlan, TripRoute } from "../api/types";
import { durationText, groupName, kindName, routeGroups, ROUTE_STYLES } from "../lib/routes";
import {
  clockIST,
  emptyPlace,
  fromIstInput,
  googleMapsUrl,
  isSet,
  MAX_STOPS,
  modeInfo,
  placeBadge,
  placeRole,
  toIstInput,
  TRIP_MODES,
  whenIST,
  type TripPlace,
  type TripState,
} from "../lib/trip";
import { tr } from "../i18n";
import { formatIST } from "../lib/time";
import Info from "./Info";
import { hhmmIST, loadSchool, nextIST, saveSchool, SCHOOL_TIMES, toPlace, toSaved, type SchoolPlaces } from "../lib/school";
import PinBadge from "./PinBadge";
import PlaceInput, { type SearchBias } from "./PlaceInput";

const dayText = (d: string) => formatIST(`${d}T06:30:00Z`, "day"); // an IST date, in the chosen language

function errorText(error: Error, places: TripPlace[]): string {
  if (error instanceof ApiError) {
    if (error.point != null && places[error.point]) {
      const name = placeRole(error.point, places.length).toLowerCase();
      if (error.message.startsWith("no road"))
        return tr("routes.err.noRoad", {
          where: error.point === 0 ? tr("routes.err.start") : error.point === places.length - 1 ? tr("routes.err.destination") : name,
        });
      return `${placeRole(error.point, places.length)}: ${error.message}.`;
    }
    if (error.status === 503) return tr("routes.err.router");
    if (error.message.includes("Connection between locations not found")) return tr("routes.err.connection");
    return error.message.charAt(0).toUpperCase() + error.message.slice(1) + ".";
  }
  return tr("routes.err.other");
}

interface Props {
  /** Open the "Walk / cycle to school" preset at once (Home's button). */
  schoolStart?: boolean;
  trip: TripState;
  setTrip: (update: (s: TripState) => TripState) => void;
  stations: Station[];
  bias: SearchBias | null;
  plan: TripPlan | undefined;
  loading: boolean;
  error: Error | undefined;
  best: BestTimes | undefined;
  bestState: "idle" | "loading" | "error";
  onFindBest: () => void;
  locating: boolean;
  locateError: string | null;
  onUseLocation: () => void;
  onClose: () => void;
  phone: boolean;
  /** A low screen (a phone held sideways): the side panel takes the full height. */
  short?: boolean;
  sheetRef?: Ref<HTMLElement>;
  /** Walk/cycle: the quiet-street route drawn on the map instead of the picked one. */
  quietShown?: boolean;
  onQuiet?: (shown: boolean) => void;
}

// The route planner: places (search, my location, map taps), up to 5 stops (drag to
// reorder), travel mode, departure, then the fastest / balanced / cleanest routes in plain
// words, Google Maps and share links, the λ slider and the best time to leave.
// Phones: a bottom sheet; once routes arrive the places fold into one summary line.
export default function RoutePlanner(props: Props) {
  const { trip, setTrip, stations, bias, plan, loading, error, phone, short = false, sheetRef } = props;
  const places = trip.places;
  const n = places.length;
  const complete = places.filter(isSet).length >= 2 && isSet(places[0]) && isSet(places[n - 1]);
  // Phones: the sheet has sizes. "edit": the places and options; "peek": a summary line,
  // the three routes and the Google Maps / share buttons; "full": also the details, the
  // slider and the best time; "mini": one line, the map free. New routes after editing
  // open "peek". Wider screens always show everything.
  const [size, setSize] = useState<"edit" | "peek" | "full" | "mini">("edit");
  const planKey = plan ? `${plan.depart_utc}-${plan.fastest.distance_km}-${plan.mode}` : null;
  useEffect(() => {
    if (phone && planKey) setSize((s) => (s === "edit" ? "peek" : s));
  }, [phone, planKey]);
  const mini = phone && size === "mini";
  const showInputs = !phone || size === "edit" || !plan;
  const showDetails = !phone || size === "full";

  const setPlace = (i: number, p: TripPlace) =>
    setTrip((s) => ({ ...s, places: s.places.map((x, k) => (k === i ? p : x)) }));
  const clearPlace = (i: number) => setPlace(i, { ...emptyPlace(), key: places[i].key });
  const removeStop = (i: number) => setTrip((s) => ({ ...s, places: s.places.filter((_, k) => k !== i) }));
  const addStop = () =>
    setTrip((s) =>
      s.places.length - 2 >= MAX_STOPS ? s : { ...s, places: [...s.places.slice(0, -1), emptyPlace(), s.places[s.places.length - 1]] },
    );
  const moveStop = (from: number, to: number) =>
    setTrip((s) => {
      const last = s.places.length - 1;
      const target = Math.max(1, Math.min(last - 1, to));
      if (from === target || from < 1 || from >= last) return s;
      const list = [...s.places];
      const [item] = list.splice(from, 1);
      list.splice(target, 0, item);
      return { ...s, places: list };
    });
  // Clear: an empty start and destination (the next map taps set A, then B).
  const clearAll = () => setTrip((s) => ({ ...s, places: [emptyPlace(), emptyPlace()] }));
  const swap = () =>
    setTrip((s) => {
      const list = [...s.places];
      [list[0], list[list.length - 1]] = [list[list.length - 1], list[0]];
      return { ...s, places: [list[0], ...list.slice(1, -1).reverse(), list[list.length - 1]] };
    });

  // Stops: drag the handle (mouse or finger) or use the arrow keys on it.
  const rows = useRef<(HTMLDivElement | null)[]>([]);
  const [drag, setDrag] = useState<{ index: number; startY: number; dy: number; height: number } | null>(null);

  const position = phone
    ? "inset-x-0 bottom-0 max-h-[78dvh] rounded-t-2xl pb-[max(0.75rem,env(safe-area-inset-bottom))]"
    : short
      ? "right-3 top-3 w-[23.5rem] max-h-[calc(100%-1.5rem)] rounded-xl" // low screens: all the height
      : "right-3 top-3 w-[23.5rem] max-h-[calc(100%-7.5rem)] rounded-xl"; // zoom buttons below
  const fastest = plan?.fastest;
  const chosen: TripRoute | undefined = plan ? plan[trip.pick] : undefined;

  return (
    <section
      ref={sheetRef}
      aria-label={tr("routes.title")}
      className={`absolute z-30 flex flex-col overflow-hidden bg-white text-neutral-900 shadow-lg ${position}`}
    >
      <header className="flex shrink-0 items-start justify-between gap-2 px-3 pt-2.5">
        <div className="min-w-0">
          <h2 className="text-sm font-semibold">{tr("routes.title")}</h2>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {phone && plan && (
            <button type="button" onClick={() => setSize(mini ? "peek" : "mini")} aria-expanded={!mini}
              className="min-h-11 rounded-full px-3 text-xs font-semibold text-blue-800 hover:bg-neutral-100 sm:min-h-9">
              {mini ? tr("routes.routesBtn") : tr("routes.mapBtn")}
            </button>
          )}
          <button type="button" onClick={props.onClose} aria-label={tr("routes.close")}
            className="flex size-11 items-center justify-center rounded-full text-lg text-neutral-600 hover:bg-neutral-100 sm:size-9">
            ×
          </button>
        </div>
      </header>

      <div className={`min-h-0 overflow-y-auto px-3 pb-3 ${mini ? "hidden" : ""}`}>
        {showInputs ? (
          <div className="mt-2 space-y-1.5">
            {places.map((p, i) => {
              const role = placeRole(i, n);
              const stop = i > 0 && i < n - 1;
              const dragging = drag?.index === i;
              return (
                <div
                  key={p.key}
                  ref={(el) => {
                    rows.current[i] = el;
                  }}
                  style={dragging ? { transform: `translateY(${drag.dy}px)`, zIndex: 10, position: "relative" } : undefined}
                  className={dragging ? "rounded-lg bg-white shadow-lg" : ""}
                >
                  <PlaceInput
                    role={role}
                    badge={<PinBadge text={placeBadge(i, n)} size={22} />}
                    place={p}
                    stations={stations}
                    bias={bias}
                    placeholder={i === 0 ? tr("routes.ph.from") : i === n - 1 ? tr("routes.ph.to") : tr("routes.ph.stop")}
                    problem={error instanceof ApiError && error.point === i ? errorText(error, places) : null}
                    onPick={(q) => setPlace(i, q)}
                    onClear={() => clearPlace(i)}
                  >
                    {i === 0 && (
                      <button type="button" onClick={props.onUseLocation} disabled={props.locating}
                        aria-label={tr("routes.myLocation")} title={tr("routes.myLocation")}
                        className="flex size-11 shrink-0 items-center justify-center rounded-lg text-blue-800 hover:bg-blue-50 disabled:opacity-50 sm:size-10">
                        <svg viewBox="0 0 24 24" className={`size-5 ${props.locating ? "animate-pulse" : ""}`} fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                          <circle cx="12" cy="12" r="4" />
                          <path d="M12 2v3M12 19v3M2 12h3M19 12h3" />
                        </svg>
                      </button>
                    )}
                    {stop && (
                      <>
                        <button
                          type="button"
                          aria-label={tr("routes.move", { stop: role.toLowerCase() })}
                          title={tr("routes.move", { stop: role.toLowerCase() })}
                          className="flex size-11 shrink-0 cursor-grab touch-none items-center justify-center rounded-lg text-neutral-500 hover:bg-neutral-100 active:cursor-grabbing sm:size-10"
                          onPointerDown={(e) => {
                            e.currentTarget.setPointerCapture(e.pointerId);
                            const h = rows.current[i]?.getBoundingClientRect().height ?? 48;
                            setDrag({ index: i, startY: e.clientY, dy: 0, height: h + 6 });
                          }}
                          onPointerMove={(e) => drag?.index === i && setDrag({ ...drag, dy: e.clientY - drag.startY })}
                          onPointerUp={() => {
                            if (drag?.index === i) moveStop(i, i + Math.round(drag.dy / drag.height));
                            setDrag(null);
                          }}
                          onPointerCancel={() => setDrag(null)}
                          onKeyDown={(e) => {
                            if (e.key === "ArrowUp" || e.key === "ArrowDown") {
                              e.preventDefault();
                              moveStop(i, i + (e.key === "ArrowUp" ? -1 : 1));
                            }
                          }}
                        >
                          <svg viewBox="0 0 24 24" className="size-5" fill="currentColor" aria-hidden="true">
                            <circle cx="9" cy="6" r="1.6" /><circle cx="15" cy="6" r="1.6" /><circle cx="9" cy="12" r="1.6" />
                            <circle cx="15" cy="12" r="1.6" /><circle cx="9" cy="18" r="1.6" /><circle cx="15" cy="18" r="1.6" />
                          </svg>
                        </button>
                        <button type="button" onClick={() => removeStop(i)} aria-label={tr("routes.remove", { stop: role.toLowerCase() })} title={tr("routes.remove", { stop: role.toLowerCase() })}
                          className="flex size-11 shrink-0 items-center justify-center rounded-lg text-lg text-neutral-500 hover:bg-neutral-100 sm:size-10">
                          −
                        </button>
                      </>
                    )}
                  </PlaceInput>
                </div>
              );
            })}
            {props.locateError && <p className="text-xs text-red-700">{props.locateError}</p>}
            <div className="flex items-center gap-2 pl-7">
              <button type="button" onClick={addStop} disabled={n - 2 >= MAX_STOPS}
                className="min-h-9 rounded-lg px-2 text-xs font-semibold text-blue-800 hover:bg-blue-50 disabled:text-neutral-400">
                {tr("routes.addStop")}{n - 2 >= MAX_STOPS ? tr("routes.upTo5") : ""}
              </button>
              <button type="button" onClick={swap} aria-label={tr("routes.swapLabel")}
                className="min-h-9 rounded-lg px-2 text-xs font-semibold text-blue-800 hover:bg-blue-50">
                {tr("routes.swap")}
              </button>
              <button type="button" onClick={clearAll} disabled={!places.some(isSet)}
                className="min-h-9 rounded-lg px-2 text-xs font-semibold text-blue-800 hover:bg-blue-50 disabled:text-neutral-400">
                {tr("routes.clear")}
              </button>
            </div>

            <div role="group" aria-label={tr("routes.mode")} className="flex flex-wrap gap-1 pt-1">
              {TRIP_MODES.map((m) => (
                <button key={m.mode} type="button" aria-pressed={trip.mode === m.mode}
                  onClick={() => setTrip((s) => ({ ...s, mode: m.mode }))}
                  className={`min-h-9 rounded-full border px-3 text-xs font-semibold ${
                    trip.mode === m.mode ? "border-blue-800 bg-blue-800 text-white" : "border-neutral-300 text-neutral-700 hover:bg-neutral-100"
                  }`}>
                  {tr(`mode.${m.mode}`)}
                </button>
              ))}
            </div>
            <SchoolTrip trip={trip} setTrip={setTrip} autoStart={props.schoolStart ?? false} />

            <div className="flex flex-wrap items-center gap-2 pt-1 text-xs">
              <div role="group" aria-label={tr("routes.departure")} className="inline-flex rounded-lg bg-neutral-100 p-0.5">
                {[
                  { now: true, text: tr("routes.leaveNow") },
                  { now: false, text: tr("routes.leaveAt") },
                ].map((o) => (
                  <button key={o.text} type="button" aria-pressed={(trip.depart == null) === o.now}
                    onClick={() =>
                      setTrip((s) => ({ ...s, depart: o.now ? null : (s.depart ?? new Date(Date.now() + 3_600_000).toISOString()) }))
                    }
                    className={`min-h-9 rounded-md px-2.5 font-semibold ${(trip.depart == null) === o.now ? "bg-white text-neutral-900 shadow" : "text-neutral-600"}`}>
                    {o.text}
                  </button>
                ))}
              </div>
              {trip.depart != null && (
                <label className="flex items-center gap-1">
                  <span className="sr-only">{tr("routes.departTime")}</span>
                  <input type="datetime-local" value={toIstInput(trip.depart)}
                    min={toIstInput(new Date().toISOString())}
                    max={toIstInput(new Date(Date.now() + 7 * 86_400_000).toISOString())}
                    onChange={(e) => e.target.value && setTrip((s) => ({ ...s, depart: fromIstInput(e.target.value) }))}
                    className="min-h-9 rounded-md border border-neutral-300 bg-white px-1.5 text-base sm:text-xs" />
                  <span className="text-neutral-600">IST</span>
                </label>
              )}
            </div>
          </div>
        ) : (
          <div className="mt-2 flex items-center gap-2 rounded-lg bg-neutral-50 p-2 text-xs">
            <p className="min-w-0 flex-1 leading-snug">
              <strong>{places[0].label}</strong> → <strong>{places[n - 1].label}</strong>
              {n > 2 && ` · ${n === 3 ? tr("routes.oneStop") : tr("routes.stops", { n: n - 2 })}`} · {modeInfo(trip.mode).label} ·{" "}
              {trip.depart ? tr("routes.leave", { when: whenIST(trip.depart) }) : tr("routes.leaveNowLower")}
            </p>
            <button type="button" onClick={() => setSize("edit")} className="min-h-11 min-w-11 shrink-0 rounded-md px-2 font-semibold text-blue-800 hover:bg-blue-100">
              {tr("routes.edit")}
            </button>
          </div>
        )}

        {/* ---------------------------------------------------- results */}
        <div aria-live="polite" className="mt-3">
          {!complete && (
            <p className="text-xs text-neutral-600">{tr("routes.choose")}</p>
          )}
          {complete && loading && !plan && <p className="text-xs text-neutral-600">{tr("routes.finding")}</p>}
          {complete && error && !(error instanceof ApiError && error.point != null) && (
            <p role="alert" className="text-xs text-red-700">{errorText(error, places)}</p>
          )}
        </div>
        {complete && plan && fastest && chosen && (
          <div className={loading ? "opacity-60" : ""}>
            {phone && !showDetails && !showInputs ? (
              <CompactCards plan={plan} pick={trip.pick} onPick={(pick) => setTrip((s) => ({ ...s, pick }))} />
            ) : (
              <>
                <ul className="space-y-1.5">
                  {routeGroups(plan).map((kinds: RouteKind[]) => {
                    const kind = kinds[0];
                    const r = plan[kind];
                    const selected = kinds.includes(trip.pick);
                    return (
                      <li key={kind}>
                        <button type="button" aria-pressed={selected} onClick={() => setTrip((s) => ({ ...s, pick: kind }))}
                          className={`flex min-h-11 w-full items-center gap-2 rounded-lg border px-2 py-1.5 text-left text-xs ${
                            selected ? "border-neutral-900 bg-neutral-50" : "border-neutral-200 hover:bg-neutral-50"
                          }`}>
                          <span className="flex shrink-0 flex-col gap-0.5" aria-hidden="true">
                            {kinds.map((k) => (
                              <span key={k} className="h-1.5 w-5 rounded-full" style={{ backgroundColor: ROUTE_STYLES[k].color }} />
                            ))}
                          </span>
                          <span className="min-w-0 text-sm font-semibold">{groupName(kinds)}</span>
                          <span className="ml-auto shrink-0 whitespace-nowrap text-right tabular-nums text-neutral-700">
                            {durationText(r.time_minutes)} · {Math.round(r.distance_km)} km
                            <span className="block font-semibold text-neutral-900">
                              {doseText(r)}
                              {kind !== "fastest" && ` · ${savedText(r, fastest)}`}
                            </span>
                          </span>
                        </button>
                      </li>
                    );
                  })}
                </ul>
                <SameRoadNote plan={plan} />
              </>
            )}
            <div className="mt-1.5 flex flex-wrap items-center gap-x-3">
              <BestTime {...props} />
              <HowCalculated plan={plan} route={props.quietShown && plan.quiet ? plan.quiet : chosen} />
            </div>

            {plan.street_level && plan.quiet && (
              <QuietCompare plan={plan} shown={props.quietShown ?? false} onToggle={(v) => props.onQuiet?.(v)} />
            )}
            <RouteActions plan={plan} route={chosen} trip={trip} />
            {phone && size !== "full" && (
              <button type="button" onClick={() => setSize("full")}
                className="mt-1 min-h-11 w-full rounded-lg text-xs font-semibold text-blue-800 hover:bg-blue-50">
                {tr("routes.more")}
              </button>
            )}
            {showDetails && (
              <>
                <label className="mt-3 block text-xs font-semibold text-neutral-700">
                  {tr("routes.balance")}
                  <input type="range" min={0} max={1} step={0.05} value={trip.lambda}
                    onChange={(e) => setTrip((s) => ({ ...s, lambda: Number(e.target.value) }))}
                    className="mt-1 block w-full accent-orange-600" aria-valuetext={tr("routes.weight", { p: Math.round(trip.lambda * 100) })} />
                  <span className="flex justify-between text-[11px] font-normal text-neutral-600">
                    <span>{kindName("fastest")}</span>
                    <span>{tr("routes.cleanAir")}</span>
                  </span>
                </label>
                {phone && (
                  <button type="button" onClick={() => setSize("peek")}
                    className="mt-2 min-h-10 w-full rounded-lg text-xs font-semibold text-blue-800 hover:bg-blue-50">
                    {tr("routes.less")}
                  </button>
                )}
              </>
            )}
          </div>
        )}
      </div>
      {mini && chosen && (
        <p className="px-3 pb-2 text-xs">
          <strong>{kindName(trip.pick)}:</strong> {durationText(chosen.time_minutes)} · {Math.round(chosen.distance_km)} km ·{" "}
          {tr("routes.arriveShort", { time: clockIST(chosen.arrive_utc) })}
        </p>
      )}
    </section>
  );
}

/** Phones, peek: the distinct routes side by side (name, time, PM2.5 dose, against the fastest). */
function CompactCards({ plan, pick, onPick }: { plan: TripPlan; pick: RouteKind; onPick: (k: RouteKind) => void }) {
  const fastest = plan.fastest;
  const groups = routeGroups(plan);
  return (
    <>
      <div role="group" aria-label={tr("map.routes")} className={`grid gap-1.5 ${groups.length === 1 ? "grid-cols-1" : groups.length === 2 ? "grid-cols-2" : "grid-cols-3"}`}>
        {groups.map((kinds) => {
          const kind = kinds[0];
          const r = plan[kind];
          const on = kinds.includes(pick);
          return (
            <button key={kind} type="button" aria-pressed={on} onClick={() => onPick(kind)}
              className={`min-h-11 rounded-lg border px-1.5 py-1.5 text-left text-xs ${on ? "border-neutral-900 bg-neutral-50" : "border-neutral-200"}`}>
              <span className="flex items-center gap-1 font-semibold">
                <span className="h-1.5 w-3 shrink-0 rounded-full" style={{ backgroundColor: ROUTE_STYLES[kind].color }} aria-hidden="true" />
                {groupName(kinds)}
              </span>
              {groups.length === 1 ? (
                <span className="block tabular-nums">
                  {durationText(r.time_minutes)} · {Math.round(r.distance_km)} km · <span className="text-neutral-700">{doseText(r)}</span>
                </span>
              ) : (
                <>
                  <span className="block tabular-nums">{durationText(r.time_minutes)} · {Math.round(r.distance_km)} km</span>
                  <span className="block tabular-nums text-neutral-700">{doseText(r)}</span>
                </>
              )}
              {kind !== "fastest" && <span className="block truncate text-[11px] font-semibold">{savedText(r, fastest)}</span>}
            </button>
          );
        })}
      </div>
      <SameRoadNote plan={plan} />
    </>
  );
}

/** "PM2.5 99 µg/m³·h": the PM2.5 breathed on the trip (mode factor x PM2.5 x hours). */
function doseText(r: TripRoute): string {
  const v = r.exposure >= 10 ? Math.round(r.exposure) : Math.round(r.exposure * 10) / 10;
  return tr("routes.dose", { v });
}

/** A plain line when two or all three choices are the same road (never silently one row). */
function SameRoadNote({ plan }: { plan: TripPlan }) {
  const groups = routeGroups(plan);
  if (groups.length === 3) return null;
  const merged = groups.filter((g) => g.length > 1);
  const text =
    groups.length === 1
      ? plan.candidates <= 1
        ? tr("routes.same.one")
        : tr("routes.same.all", { n: plan.candidates })
      : tr("routes.same.two", { a: kindName(merged[0][0]), b: kindName(merged[0][1]) });
  return <p className="mt-1.5 text-xs text-neutral-700">{text}</p>;
}

/** "−13 % pollution" against the fastest route ("same roads" when it is the same). */
function savedText(r: TripRoute, fastest: TripRoute): string {
  if (r.same_as) return tr("routes.sameRoads");
  const pct = fastest.exposure > 0 ? Math.round(100 * (1 - r.exposure / fastest.exposure)) : 0;
  return pct >= 1 ? tr("routes.pct.less", { p: pct }) : pct <= -1 ? tr("routes.pct.more", { p: -pct }) : tr("routes.pct.same");
}

interface RouteProps {
  plan: TripPlan;
  route: TripRoute;
  trip: TripState;
}

/** Google Maps (turn by turn) and share link for the picked route. */
function RouteActions({ plan, route, trip }: RouteProps) {
  const [copied, setCopied] = useState(false);
  const share = async () => {
    const url = window.location.href;
    try {
      if (navigator.share) await navigator.share({ title: tr("routes.title"), url });
      else {
        await navigator.clipboard.writeText(url);
        setCopied(true);
        window.setTimeout(() => setCopied(false), 2500);
      }
    } catch {
      // share sheet closed, or no clipboard: nothing to do
    }
  };
  return (
    <div className="mt-2">
      <div className="flex flex-wrap gap-2">
        <a href={googleMapsUrl(trip.places, route, plan.mode)} target="_blank" rel="noopener noreferrer"
          title={plan.mode === "bus" ? tr("routes.googleBus") : route.google_waypoints.length > 3 ? tr("routes.googleMany") : undefined}
          className="inline-flex min-h-11 items-center rounded-lg bg-blue-800 px-3 text-xs font-semibold text-white hover:bg-blue-900">
          {tr("routes.google")}
        </a>
        <button type="button" onClick={share}
          className="inline-flex min-h-11 items-center rounded-lg border border-neutral-300 bg-white px-3 text-xs font-semibold text-neutral-800 hover:bg-neutral-100">
          {copied ? tr("routes.copied") : tr("routes.share")}
        </button>
      </div>
    </div>
  );
}

/** "ⓘ How is this calculated?": three short lines (the formula, where PM2.5 comes from, roads). */
function HowCalculated({ plan, route }: { plan: TripPlan; route: TripRoute }) {
  const mode = modeInfo(plan.mode);
  const cycle = plan.typical_cycle ? tr("routes.how.cycle") : "";
  const basis =
    route.forecast_share >= 0.995
      ? tr("routes.how.fc")
      : route.forecast_share > 0
        ? tr("routes.how.mixed", { p: Math.round(route.forecast_share * 100), day: dayText(plan.base_date) })
        : tr("routes.how.est", { day: dayText(plan.base_date), cycle });
  const factor = plan.street_level && route.mean_pm25 > 0 ? (route.breathed_pm25 / route.mean_pm25).toFixed(2) : plan.mode_factor;
  const extra = route.forecast_share < 0.995
    ? [plan.satellite_day ? tr("estimate.satellite", { day: dayText(plan.satellite_day) }) : "",
       plan.weather_forecast ? tr("estimate.weatherForecast") : ""].filter(Boolean).join(" ")
    : "";  // prettier-ignore
  return (
    <Info label={tr("routes.how")} text={tr("routes.how")} wide>
      <ul>
        <li>{tr("routes.how.exposure", { mode: mode.label, f: factor })}</li>
        <li>{basis}{extra && ` ${extra}`}</li>
        <li>{tr("routes.how.roads")}</li>
      </ul>
    </Info>
  );
}

/** "Best: 09:30 (−13 %) · Also good: 18:00 (−9 %)", or "Leaving now is fine". A tap plans
 *  the trip for that time. The scan (every 30 min, next 24 h) starts once the routes are shown. */
function BestTime({ best, bestState, onFindBest, trip, setTrip, plan }: Props) {
  if (!plan) return null;
  if (bestState === "loading" || (!best && bestState === "idle")) return <p className="text-xs text-neutral-600">{tr("routes.bestChecking")}</p>;
  if (!best || best.mode !== plan.mode) {
    return (
      <button type="button" onClick={onFindBest} className="min-h-9 text-xs font-semibold text-blue-800 hover:underline">
        {bestState === "error" ? tr("routes.bestError") : tr("routes.bestBtn")}
      </button>
    );
  }
  const until = best.forecast_until_utc ? whenIST(best.forecast_until_utc) : "";
  if (!best.advice_available) {
    // Always say why (docs/routing_v2.md): no forecast, or the forecast is too short for this trip.
    const why = best.no_advice_reason ?? (until ? "trip_too_long" : "no_forecast");
    const text =
      why === "no_forecast" || !until
        ? tr("routes.noForecast")
        : why === "too_few_departures"
          ? tr("routes.noAdvice.short", { until })
          : tr("routes.noAdvice.long", { until });
    return <p className="min-h-9 py-2 text-xs text-neutral-700">{text}</p>;
  }
  const top = (best.top ?? []).filter((x) => x.kind === trip.pick);
  if (!top.length) {
    const b = best.best.find((x) => x.kind === trip.pick);
    const p = b ? Math.floor(b.saving_pct * 10) / 10 : 0; // one decimal, never rounded up to the 5 % rule
    return (
      <p className="min-h-9 py-2 text-xs text-neutral-800">
        <span className="font-semibold">{tr("routes.nowFine")}</span>
        {": "}
        {b && p >= 0.5
          ? tr("routes.nowFine.best", { time: clockIST(b.depart_utc), p, until })
          : tr("routes.nowFine.none", { until })}
      </p>
    );
  }
  return (
    <p className="flex flex-wrap items-center gap-x-1.5 text-xs">
      {top.map((b, i) => {
        const on = trip.depart != null && Math.abs(Date.parse(trip.depart) - Date.parse(b.depart_utc)) < 60_000;
        return (
          <span key={b.depart_utc} className="inline-flex items-center gap-1">
            {i > 0 && <span aria-hidden="true" className="text-neutral-400">·</span>}
            <span className="font-semibold">{i === 0 ? tr("routes.best") : tr("routes.alsoGood")}:</span>
            <button type="button" aria-pressed={on}
              aria-label={tr("routes.bestAria", { when: whenIST(b.depart_utc), p: Math.round(b.saving_pct) })}
              onClick={() => setTrip((s) => ({ ...s, depart: b.depart_utc }))}
              className={`min-h-9 rounded-md px-1.5 font-semibold tabular-nums ${on ? "bg-blue-800 text-white" : "text-blue-800 underline decoration-dotted underline-offset-2 hover:bg-blue-50"}`}>
              {clockIST(b.depart_utc)} (−{Math.round(b.saving_pct)} %)
            </button>
          </span>
        );
      })}
      <span className="text-neutral-700">{tr("routes.vsNow")}</span>
    </p>
  );
}

/** Walk/cycle: the quiet-street route against the fastest, in plain words (an estimate). */
function QuietCompare({ plan, shown, onToggle }: { plan: TripPlan; shown: boolean; onToggle: (v: boolean) => void }) {
  const f = plan.fastest;
  const q = plan.quiet!;
  if (q.same_as != null || f.busy_km - q.busy_km < 0.05) {
    return (
      <p className="mt-2 rounded-lg bg-neutral-50 p-2 text-xs text-neutral-700">
        {f.busy_km < 0.05 ? tr("routes.quiet.noneBusy") : tr("routes.quiet.noAlternative", { km: f.busy_km.toFixed(1) })}
      </p>
    );
  }
  const added = q.time_minutes - f.time_minutes;
  const pct = (a: number, b: number) => (a > 0 ? Math.round((100 * (a - b)) / a) : 0);
  const p = pct(f.exposure, q.exposure);
  const lo = f.exposure_low != null && q.exposure_low != null ? pct(f.exposure_low, q.exposure_low) : p;
  const hi = f.exposure_high != null && q.exposure_high != null ? pct(f.exposure_high, q.exposure_high) : p;
  const [a, b] = [Math.min(lo, hi), Math.max(lo, hi)];
  const air =
    Math.abs(p) < 2
      ? tr("routes.quiet.same")
      : p > 0
        ? tr("routes.quiet.less", { p, a, b })
        : tr("routes.quiet.more", { p: -p, a: -b, b: -a });
  const short = Math.abs(p) < 2 ? tr("routes.pct.same") : p > 0 ? tr("routes.pct.less", { p }) : tr("routes.pct.more", { p: -p });
  return (
    <div className="mt-2 rounded-lg border border-emerald-200 bg-emerald-50/60 p-2 text-xs leading-snug text-neutral-800">
      <p className="flex flex-wrap items-center gap-x-1">
        <strong>{tr("routes.quiet.title")}:</strong>
        {added >= 1 ? tr("routes.longer", { d: durationText(added) }) : tr("routes.aboutAsFast")}, {short}
        <Info label={tr("routes.quiet.title")}>
          {tr("routes.quiet.compare", {
            d: added >= 1 ? tr("routes.longer", { d: durationText(added) }) : tr("routes.aboutAsFast"),
            km: (f.busy_km - q.busy_km).toFixed(1),
            air,
          })}
          {p <= -2 && <> {tr("routes.quiet.why")}</>}{" "}
          {tr("routes.streetFactors", { busy: plan.mode_factor, quiet: plan.quiet_factor ?? plan.mode_factor })}
        </Info>
      </p>
      <button type="button" aria-pressed={shown} onClick={() => onToggle(!shown)}
        className="min-h-9 font-semibold text-blue-800 hover:underline">
        {shown ? tr("routes.quiet.hide") : tr("routes.quiet.show")}
      </button>
    </div>
  );
}

/** "Walk / cycle to school": saved Home and School, and school-time departures. */
function SchoolTrip({ trip, setTrip, autoStart }: { trip: TripState; setTrip: (u: (s: TripState) => TripState) => void; autoStart: boolean }) {
  const [open, setOpen] = useState(false);
  const [saved, setSaved] = useState<SchoolPlaces>(loadSchool);
  const n = trip.places.length;
  const update = (next: SchoolPlaces) => {
    setSaved(next);
    saveSchool(next);
  };
  const start = () => {
    setOpen(true);
    setTrip((s) => ({
      ...s,
      mode: s.mode === "walk" || s.mode === "cycle" ? s.mode : "walk",
      places:
        saved.home && saved.school ? [toPlace(saved.home), toPlace(saved.school)] : s.places,
      depart: s.depart ?? nextIST("08:00"),
    }));
  };
  useEffect(() => {
    if (autoStart) start();
    // once, when the planner opens from Home's button
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  if (!open) {
    return (
      <button type="button" onClick={start}
        className="mt-1 min-h-9 rounded-full border border-emerald-700 px-3 text-xs font-semibold text-emerald-800 hover:bg-emerald-50">
        {tr("school.button")}
      </button>
    );
  }
  const row = (which: "home" | "school", place: TripPlace) => {
    const s = saved[which];
    return (
      <p className="flex flex-wrap items-center gap-x-2">
        <span className="font-semibold">{tr(`school.${which}`)}:</span>
        <span className="min-w-0 truncate text-neutral-700">{s ? s.label || tr("school.saved") : tr("school.notSaved")}</span>
        <button type="button" disabled={!isSet(place)}
          onClick={() => update({ ...saved, [which]: toSaved(place) })}
          className="min-h-9 font-semibold text-blue-800 hover:underline disabled:text-neutral-400">
          {tr(which === "home" ? "school.saveHome" : "school.saveSchool")}
        </button>
      </p>
    );
  };
  return (
    <div className="mt-1 space-y-1 rounded-lg border border-emerald-200 bg-emerald-50/60 p-2 text-xs">
      <p className="flex items-center gap-1 font-semibold text-emerald-900">
        {tr("school.title")}
        <Info label={tr("school.title")}>{tr("school.device")}</Info>
      </p>
      {row("home", trip.places[0])}
      {row("school", trip.places[n - 1])}
      <div role="group" aria-label={tr("school.times")} className="flex flex-wrap gap-1">
        {SCHOOL_TIMES.map((hhmm) => {
          const on = trip.depart != null && hhmmIST(trip.depart) === hhmm;
          return (
            <button key={hhmm} type="button" aria-pressed={on}
              onClick={() => setTrip((s) => ({ ...s, depart: nextIST(hhmm) }))}
              className={`min-h-9 rounded-md border px-2 font-semibold tabular-nums ${on ? "border-blue-800 bg-blue-800 text-white" : "border-neutral-300 bg-white text-neutral-700"}`}>
              {hhmm}
            </button>
          );
        })}
      </div>
    </div>
  );
}
