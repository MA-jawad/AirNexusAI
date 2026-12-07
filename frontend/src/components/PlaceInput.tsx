import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { api } from "../api/client";
import type { Place, Station } from "../api/types";
import { tr } from "../i18n";
import { stationLabel, type TripPlace } from "../lib/trip";

const DEBOUNCE_MS = 300;
const MIN_CHARS = 3;
const MAX_STATIONS = 3;

export interface SearchBias {
  lat: number;
  lon: number;
  zoom: number;
}

// Answers already received, per text and map area: typing the same again costs nothing.
const cache = new Map<string, Place[]>();
const cacheKey = (q: string, bias: SearchBias | null) =>
  `${q.trim().toLowerCase()}|${bias ? `${bias.lat.toFixed(1)},${bias.lon.toFixed(1)},${Math.round(bias.zoom)}` : ""}`;

interface Option {
  key: string;
  name: string;
  detail: string;
  lat: number;
  lon: number;
  stationId?: number;
}

function stationOptions(stations: Station[], q: string): Option[] {
  const text = q.trim().toLowerCase();
  if (text.length < 2) return [];
  return stations
    .filter((s) => `${s.city} ${s.station}`.toLowerCase().includes(text))
    .slice(0, MAX_STATIONS)
    .map((s) => ({ key: `st-${s.id}`, name: stationLabel(s), detail: tr("search.station"), lat: s.lat, lon: s.lon, stationId: s.id }));
}

interface Props {
  role: string; // "From", "Stop 1", "To"
  badge: ReactNode;
  place: TripPlace;
  stations: Station[];
  bias: SearchBias | null;
  placeholder: string;
  /** This point could not be routed (e.g. no road near it). */
  problem?: string | null;
  onPick: (p: TripPlace) => void;
  onClear: () => void;
  /** Buttons after the box (use my location, remove, drag handle). */
  children?: ReactNode;
}

// A search box with suggestions: matching stations first, then addresses and places from
// the address search (our API -> Photon, OpenStreetMap). It asks 300 ms after the last key
// press, from 3 characters on; the text only changes the trip once a suggestion is picked.
export default function PlaceInput({ role, badge, place, stations, bias, placeholder, problem, onPick, onClear, children }: Props) {
  const id = useId();
  const listId = `${id}-list`;
  const [text, setText] = useState(place.label);
  const [focused, setFocused] = useState(false);
  const [open, setOpen] = useState(false);
  const [found, setFound] = useState<Place[]>([]);
  const [status, setStatus] = useState<"idle" | "loading" | "error">("idle");
  const [active, setActive] = useState(0);
  const latest = useRef(0);

  // The place changed from outside (map tap, dragged pin, my location): show its name.
  useEffect(() => {
    if (!focused) setText(place.label);
  }, [place.label, place.lat, place.lon, focused]);

  useEffect(() => {
    const q = text.trim();
    if (!focused || q.length < MIN_CHARS || q === place.label) {
      setFound([]);
      setStatus("idle");
      return;
    }
    const key = cacheKey(q, bias);
    const hit = cache.get(key);
    if (hit) {
      setFound(hit);
      setStatus("idle");
      return;
    }
    setStatus("loading");
    const ticket = ++latest.current;
    const timer = window.setTimeout(() => {
      api
        .searchPlaces(q, bias ?? undefined)
        .then((places) => {
          cache.set(key, places);
          if (ticket === latest.current) {
            setFound(places);
            setStatus("idle");
          }
        })
        .catch(() => ticket === latest.current && setStatus("error"));
    }, DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [text, focused, bias, place.label]);

  const options: Option[] = [
    ...stationOptions(stations, text),
    ...found.map((p, i) => ({ key: `pl-${i}-${p.lat}-${p.lon}`, name: p.name, detail: p.detail, lat: p.lat, lon: p.lon })),
  ];
  const showList = open && focused && text.trim().length >= 2 && text.trim() !== place.label;

  const choose = (o: Option) => {
    onPick({ ...place, lat: o.lat, lon: o.lon, label: o.name, stationId: o.stationId });
    setText(o.name);
    setOpen(false);
    setFound([]);
  };

  return (
    <div className="relative flex items-center gap-1.5">
      <span aria-hidden="true" className="flex size-6 shrink-0 items-center justify-center">{badge}</span>
      <div className="relative min-w-0 flex-1">
        <input
          role="combobox"
          aria-label={role}
          aria-expanded={showList}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={showList && options[active] ? `${id}-${active}` : undefined}
          aria-invalid={problem ? true : undefined}
          className={`block min-h-11 w-full rounded-lg border bg-white py-1 pl-2.5 pr-8 text-base text-neutral-900 placeholder:text-neutral-500 sm:min-h-10 sm:text-sm ${
            problem ? "border-red-500" : "border-neutral-300"
          }`}
          placeholder={placeholder}
          value={text}
          autoComplete="off"
          enterKeyHint="search"
          onFocus={(e) => {
            setFocused(true);
            setOpen(true);
            e.currentTarget.select();
          }}
          onBlur={() => {
            setFocused(false);
            setOpen(false);
            setText(place.label); // nothing picked: back to the chosen place
          }}
          onChange={(e) => {
            setText(e.target.value);
            setOpen(true);
            setActive(0);
          }}
          onKeyDown={(e) => {
            if (!showList) return;
            if (e.key === "ArrowDown" || e.key === "ArrowUp") {
              e.preventDefault();
              const step = e.key === "ArrowDown" ? 1 : -1;
              setActive((a) => (options.length ? (a + step + options.length) % options.length : 0));
            } else if (e.key === "Enter" && options[active]) {
              e.preventDefault();
              choose(options[active]);
            } else if (e.key === "Escape") {
              setOpen(false);
              setText(place.label);
            }
          }}
        />
        {(text || place.lat != null) && (
          <button
            type="button"
            aria-label={tr("search.clear", { what: role })}
            className="absolute inset-y-0 right-0 flex w-8 items-center justify-center text-lg text-neutral-500 hover:text-neutral-800"
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => {
              setText("");
              onClear();
            }}
          >
            ×
          </button>
        )}
        {showList && (
          <ul
            id={listId}
            role="listbox"
            aria-label={tr("search.suggestions", { what: role })}
            className="absolute inset-x-0 top-full z-50 mt-1 max-h-72 overflow-y-auto rounded-lg border border-neutral-200 bg-white py-1 text-sm shadow-lg"
          >
            {options.map((o, i) => (
              <li
                key={o.key}
                id={`${id}-${i}`}
                role="option"
                aria-selected={i === active}
                className={`cursor-pointer px-3 py-2 ${i === active ? "bg-blue-50" : ""}`}
                onMouseDown={(e) => e.preventDefault()} // keep the focus: no blur before the click
                onMouseEnter={() => setActive(i)}
                onClick={() => choose(o)}
              >
                <span className="block font-semibold text-neutral-900">{o.name}</span>
                {o.detail && <span className="block truncate text-xs text-neutral-600">{o.detail}</span>}
              </li>
            ))}
            {text.trim().length < MIN_CHARS && options.length === 0 && (
              <li className="px-3 py-2 text-xs text-neutral-500">{tr("search.min3")}</li>
            )}
            {status === "loading" && <li className="px-3 py-2 text-xs text-neutral-500">{tr("search.searching")}</li>}
            {status === "error" && <li className="px-3 py-2 text-xs text-red-700">{tr("search.error")}</li>}
            {status === "idle" && text.trim().length >= MIN_CHARS && options.length === 0 && (
              <li className="px-3 py-2 text-xs text-neutral-500">{tr("search.none")}</li>
            )}
            <li className="border-t border-neutral-100 px-3 pt-1.5 text-[10px] text-neutral-500">
              {tr("search.credit")}
            </li>
          </ul>
        )}
        {problem && <p className="mt-0.5 text-xs text-red-700">{problem}</p>}
      </div>
      {children}
    </div>
  );
}
