import type { Layer, PickingInfo } from "@deck.gl/core";
import { catName, currentLang, tr } from "../i18n";
import { COORDINATE_SYSTEM } from "@deck.gl/core";
import { BitmapLayer, IconLayer, LineLayer, ScatterplotLayer } from "@deck.gl/layers";
import * as maplibregl from "maplibre-gl";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Map as MapLibre, NavigationControl, type MapRef } from "react-map-gl/maplibre";
import { api } from "../api/client";
import type { Heatmap, Station, WindField } from "../api/types";
import { DeckOverlay } from "../components/MapView";
import { useApi } from "../hooks/useApi";
import { AP_BOUNDS, BASEMAP_STYLE } from "../lib/basemap";
import { pm25Name, rampColor, rampCss, surfaceOf, valueAt, type Surface } from "../lib/heatmap";
import { SPEEDUP, useParticles } from "../lib/particles";
import { formatIST } from "../lib/time";
import { ARROW_ICON, compass, gridArrows, strideFor, windColor, windLookup, type WindArrow } from "../lib/wind";
import Info from "../components/Info";

// Pollution over time and space: the daily PM2.5 surface of the last 7 days, then the
// forecast preview 6/12/24 h after the newest data; flat or as 3D columns, with wind
// vectors and particles drifting with the wind.

const PAST_DAYS = 7;
const HORIZONS = [6, 12, 24];
const PLAY_MS = 1000;
const POOR = 90; // PM2.5 above this (24-h, µg/m³) is "Poor" or worse (CPCB)
const LEGEND_MAX = 150;
const BANDS: [string, string][] = [
  ["0–30", "Good"], ["31–60", "Satisfactory"], ["61–90", "Moderate"],
  ["91–120", "Poor"], ["121–250", "Very Poor"], ["250+", "Severe"],
];
const DAY = new Intl.DateTimeFormat("en-IN", { weekday: "short", day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
const SHORT = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", timeZone: "UTC" });

interface Frame {
  key: string;
  kind: "estimate" | "forecast";
  date?: string; // estimate: IST day
  horizon?: number; // forecast
}

interface Loaded {
  surface: Surface;
  wind?: WindField | null; // undefined: not asked yet; null: none for this frame
}

function addDays(date: string, n: number): string {
  const d = new Date(`${date}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

function frameTitle(f: Frame, h: Heatmap | undefined): string {
  if (f.kind === "estimate") return `Daily mean · ${DAY.format(new Date(`${f.date}T00:00:00Z`))}`;
  const valid = h?.valid_utc ? `${formatIST(h.valid_utc, "dayTime")} IST` : "";
  return `Forecast +${f.horizon} h · ${valid}`;
}

function Toggle({ label, checked, onChange, note, disabled }: { label: string; checked: boolean; onChange: () => void; note?: string; disabled?: boolean }) {
  return (
    <div className="flex min-h-9 items-center gap-1">
      <label className={`flex items-center gap-2.5 py-1 text-sm ${disabled ? "opacity-50" : "cursor-pointer"}`}>
        <input type="checkbox" className="size-4 accent-blue-700" checked={checked} onChange={onChange} disabled={disabled} />
        <span className="font-medium">{label}</span>
      </label>
      {note && <Info label={label}>{note}</Info>}
    </div>
  );
}

export default function VisualizationPage() {
  const mapRef = useRef<MapRef>(null);
  const newest = useApi(() => api.heatmap(), []);
  const stations = useApi(() => api.stations(), []);
  const [forecastOk, setForecastOk] = useState<number[]>([]);
  // The window's last day (?end=2026-01-29 in the URL); default: the newest day with data.
  const [params, setParams] = useSearchParams();
  const endParam = params.get("end");
  const newestDay = newest.data?.last_date;
  const firstDay = newest.data?.first_date;
  const end = endParam && newestDay && firstDay && endParam >= firstDay && endParam <= newestDay ? endParam : newestDay;
  const isLatest = end === newestDay;

  // Frames: 7 days with an estimate ending on `end`, then (only for the newest window) the
  // forecast hours that exist.
  const frames: Frame[] = useMemo(() => {
    if (!end) return [];
    const past: Frame[] = Array.from({ length: PAST_DAYS }, (_, i) => {
      const date = addDays(end, i - PAST_DAYS + 1);
      return { key: `d:${date}`, kind: "estimate", date };
    });
    const fc = isLatest ? forecastOk.map((h): Frame => ({ key: `f:${h}`, kind: "forecast", horizon: h })) : [];
    return [...past, ...fc];
  }, [end, isLatest, forecastOk]);
  const nowIndex = PAST_DAYS - 1;

  const [index, setIndex] = useState(nowIndex);
  const [playing, setPlaying] = useState(false);
  const [is3d, set3d] = useState(false);
  const [wireframe, setWireframe] = useState(false);
  const [particlesOn, setParticles] = useState(false);
  const [pinsOn, setPins] = useState(true);
  const [vectorsOn, setVectors] = useState(false);
  const [zoom, setZoom] = useState(6);

  // Cache of loaded frames (surface + wind), filled in the background.
  const cache = useRef(new Map<string, Loaded>());
  const [, setVersion] = useState(0);
  const bump = useCallback(() => setVersion((v) => v + 1), []);

  // Which forecast hours exist (the preview needs station forecasts).
  useEffect(() => {
    if (!newest.data) return;
    Promise.all(HORIZONS.map((h) => api.heatmapForecast(h).then((d) => [h, d] as const).catch(() => null))).then((rs) => {
      for (const r of rs) if (r) cache.current.set(`f:${r[0]}`, { surface: surfaceOf(r[1]) });
      setForecastOk(rs.filter((r) => r != null).map((r) => r![0]));
    });
  }, [newest.data]);

  // Surfaces: the shown frame first, then the others one by one.
  useEffect(() => {
    let stop = false;
    const order = frames.map((_, i) => i).sort((a, b) => Math.abs(a - index) - Math.abs(b - index));
    (async () => {
      for (const i of order) {
        const f = frames[i];
        if (stop || cache.current.has(f.key) || f.kind !== "estimate") continue;
        try {
          const h = await api.heatmap(f.date);
          cache.current.set(f.key, { surface: surfaceOf(h) });
          bump();
        } catch {
          // a day without an estimate stays empty
        }
      }
    })();
    return () => {
      stop = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [frames]);

  // Wind for the shown frame (daily mean, or the forecast hour), when particles or vectors are on.
  const frame = frames[Math.min(index, frames.length - 1)];
  const loaded = frame ? cache.current.get(frame.key) : undefined;
  const needWind = particlesOn || vectorsOn;
  useEffect(() => {
    if (!needWind || !frame) return;
    const entry = cache.current.get(frame.key);
    if (!entry || entry.wind !== undefined) return;
    const q = frame.kind === "estimate" ? { date: frame.date } : { horizon: frame.horizon };
    api.wind(q).then((w) => { entry.wind = w; bump(); }).catch(() => { entry.wind = null; bump(); });
  }, [needWind, frame, loaded, bump]);

  // Play: one frame per second, looping.
  useEffect(() => {
    if (!playing || !frames.length) return;
    const t = window.setInterval(() => setIndex((i) => (i + 1) % frames.length), PLAY_MS);
    return () => window.clearInterval(t);
  }, [playing, frames.length]);

  // 3D: lazy-load the column layer, tilt the camera.
  const [extrusion, setExtrusion] = useState<typeof import("../lib/extrusion") | null>(null);
  useEffect(() => {
    if (is3d && !extrusion) import("../lib/extrusion").then(setExtrusion);
    mapRef.current?.easeTo(is3d ? { pitch: 50, bearing: -15, duration: 900 } : { pitch: 0, bearing: 0, duration: 600 });
  }, [is3d, extrusion]);

  const surface = loaded?.surface ?? null;
  const wind = loaded?.wind ?? null;
  const metres = extrusion?.METRES_PER_UG ?? 300;
  const heightAt = useCallback(
    (lon: number, lat: number) => {
      if (!is3d || !surface) return 0;
      const h = surface.heatmap;
      const v = valueAt(surface, ((lon - h.west) / (h.east - h.west)) * h.width, ((h.north - lat) / (h.north - h.south)) * h.height);
      return v ? v.pm25 * metres + 300 : 0;
    },
    [is3d, surface, metres],
  );
  const lookup = useMemo(() => (wind ? windLookup(wind) : null), [wind]);
  const spawn = useMemo(() => {
    if (!wind) return null;
    return (): [number, number] => {
      const i = Math.floor(Math.random() * wind.lat.length);
      return [wind.lon[i] + (Math.random() - 0.5) * wind.step_deg, wind.lat[i] + (Math.random() - 0.5) * wind.step_deg];
    };
  }, [wind]);
  const streaks = useParticles(particlesOn, lookup, spawn, heightAt);

  // Stats of the shown surface.
  const stats = useMemo(() => {
    if (!surface) return null;
    let n = 0, sum = 0, max = 0, poor = 0;
    for (const b of surface.pm25) {
      if (!b) continue;
      const v = b - 1;
      n++;
      sum += v;
      if (v > max) max = v;
      if (v > POOR) poor++;
    }
    return { mean: sum / n, max, poor, n };
  }, [surface]);

  const st = stations.data?.stations ?? [];
  const arrows = useMemo(() => (vectorsOn && wind ? gridArrows(wind, strideFor(zoom)) : []), [vectorsOn, wind, zoom]);

  const layers: Layer[] = [];
  if (surface && !is3d)
    layers.push(new BitmapLayer({
      id: "pm25-surface", image: surface.canvas,
      bounds: [surface.heatmap.west, surface.heatmap.south, surface.heatmap.east, surface.heatmap.north],
      _imageCoordinateSystem: COORDINATE_SYSTEM.LNGLAT,
      textureParameters: { minFilter: "linear", magFilter: "linear" }, pickable: true,
    }));
  if (surface && is3d && extrusion) layers.push(extrusion.extrusionLayer(surface, wireframe));
  if (vectorsOn)
    layers.push(new IconLayer<WindArrow>({
      id: "wind", data: arrows, getPosition: (a) => [a.lon, a.lat, heightAt(a.lon, a.lat)], getIcon: () => ARROW_ICON,
      sizeUnits: "pixels", getSize: (a) => Math.min(12 + 2.5 * a.speed, 24), getAngle: (a) => -((a.direction + 180) % 360),
      getColor: (a) => [...windColor(a.speed), 240], pickable: true, updateTriggers: { getPosition: [is3d, surface] },
    }));
  if (particlesOn)
    layers.push(new LineLayer({
      id: "particles", data: streaks, getSourcePosition: (s) => s.from, getTargetPosition: (s) => s.to,
      getColor: (s) => [15, 23, 42, Math.round(210 * s.alpha)], getWidth: 1.5, widthUnits: "pixels",
    }));
  if (pinsOn)
    layers.push(new ScatterplotLayer<Station>({
      id: "stations", data: st, getPosition: (s) => [s.lon, s.lat, heightAt(s.lon, s.lat)],
      radiusUnits: "pixels", getRadius: 5, getFillColor: [255, 255, 255], getLineColor: [17, 24, 39],
      stroked: true, lineWidthUnits: "pixels", getLineWidth: 1.5, pickable: true,
      updateTriggers: { getPosition: [is3d, surface] },
    }));

  const tooltip = (info: PickingInfo) => {
    const { layer, object } = info;
    const pixel = (info as PickingInfo & { bitmap?: { pixel: [number, number] } }).bitmap?.pixel;
    if (layer?.id === "pm25-surface" && surface && pixel) {
      const v = valueAt(surface, pixel[0], pixel[1]);
      return v ? `PM2.5 ${v.pm25} µg/m³ · ${catName(pm25Name(v.pm25))}` : null;
    }
    if (layer?.id.startsWith("pm25-3d") && object) {
      const c = object as { pm25: number };
      return `PM2.5 ${c.pm25} µg/m³ · ${catName(pm25Name(c.pm25))}`;
    }
    if (layer?.id === "wind" && object) {
      const a = object as WindArrow;
      return `Wind from ${compass(a.direction)} at ${a.speed.toFixed(1)} m/s`;
    }
    if (layer?.id === "stations" && object) {
      const s = object as Station;
      return `${s.city} · ${s.station}`;
    }
    return null;
  };

  const windNote = needWind && loaded && loaded.wind === null ? "No wind data for this frame." : undefined;

  return (
    <div className="flex h-full flex-col lg:flex-row">
      <div className="relative h-[55dvh] shrink-0 lg:h-full lg:flex-[7]">
        <MapLibre
          ref={mapRef}
          mapLib={maplibregl}
          initialViewState={{ bounds: AP_BOUNDS, fitBoundsOptions: { padding: 20 } }}
          mapStyle={BASEMAP_STYLE}
          style={{ width: "100%", height: "100%" }}
          maxPitch={70}
          onZoom={(e) => setZoom(e.viewState.zoom)}
        >
          <NavigationControl position="top-right" visualizePitch />
          <DeckOverlay layers={layers} getTooltip={tooltip} pickingRadius={6} />
        </MapLibre>
        {frame && (
          <div className="pointer-events-none absolute left-3 top-3 rounded-xl bg-white/95 px-3 py-2 text-sm shadow">
            <div className="font-semibold text-neutral-900">{frameTitle(frame, surface?.heatmap)}</div>
            {frame.kind === "forecast" && <div className="text-xs text-amber-800">Preview from the station forecasts</div>}
            {!surface && <div className="text-xs text-neutral-600">Loading…</div>}
          </div>
        )}
        {particlesOn && (
          <div className="pointer-events-none absolute bottom-8 left-3 rounded-lg bg-neutral-900/75 px-2 py-1 text-[11px] text-white">
            Particles: wind sped up ×{SPEEDUP.toLocaleString("en-IN")} · {windNote ?? "lines show where air moves"}
          </div>
        )}
      </div>

      <aside aria-label="Visualization controls" className="flex-1 overflow-y-auto border-t border-neutral-200 bg-white p-4 lg:flex-[3] lg:border-l lg:border-t-0 dark:border-neutral-800 dark:bg-neutral-900">
        <h1 className="text-xl font-bold tracking-tight">{tr("viz.title")}</h1>
        {currentLang() === "te" && <p className="mt-1 text-xs text-neutral-500">{tr("page.englishOnly")}</p>}
        <p className="mt-1 text-sm text-neutral-600 dark:text-neutral-400">
          Estimated PM2.5 across Andhra Pradesh, day by day, then the forecast.
        </p>

        <section aria-label="Time" className="mt-4">
          <div className="flex items-center gap-1 text-sm font-semibold">
            {frame ? frameTitle(frame, surface?.heatmap) : "Loading…"}
            {newest.data && <Info label="Frames">
            {isLatest
              ? `"Now" is the newest day with data (${SHORT.format(new Date(`${newest.data.last_date}T00:00:00Z`))}).`
              : `An earlier week; the newest day with data is ${SHORT.format(new Date(`${newest.data.last_date}T00:00:00Z`))}. Forecast frames only follow the newest day.`}
            {isLatest && forecastOk.length > 0 && " Forecast frames: the newest day's surface scaled by each station's forecast (a preview, up to 24 h)."}
          </Info>}
          </div>
          <input
            type="range" min={0} max={Math.max(frames.length - 1, 0)} value={index}
            onChange={(e) => { setPlaying(false); setIndex(Number(e.target.value)); }}
            aria-label="Frame" aria-valuetext={frame ? frameTitle(frame, surface?.heatmap) : undefined}
            className="mt-2 w-full accent-blue-700"
          />
          <div className="relative h-4 text-[10px] text-neutral-500 dark:text-neutral-400" aria-hidden="true">
            {frames.map((f, i) => (
              <span key={f.key} className={`absolute whitespace-nowrap ${i === 0 ? "" : i === frames.length - 1 ? "-translate-x-full" : "-translate-x-1/2"}`} style={{ left: `${(100 * i) / Math.max(frames.length - 1, 1)}%` }}>
                {i === 0 || i === nowIndex ? SHORT.format(new Date(`${f.date}T00:00:00Z`)) : f.kind === "forecast" ? `+${f.horizon}h` : "·"}
              </span>
            ))}
          </div>
          <div className="mt-3 flex gap-2">
            <button type="button" onClick={() => setPlaying((p) => !p)} disabled={!frames.length}
              className="min-h-10 flex-1 rounded-lg bg-blue-700 px-3 text-sm font-semibold text-white hover:bg-blue-800">
              {playing ? "Pause" : "Play"}
            </button>
            <button type="button" onClick={() => { setPlaying(false); setIndex(nowIndex); }}
              className="min-h-10 flex-1 rounded-lg border border-neutral-300 px-3 text-sm font-semibold dark:border-neutral-700">
              {isLatest ? "Reset to now" : "Reset to last day"}
            </button>
          </div>
          <label className="mt-3 flex items-center gap-2 text-sm">
            <span className="font-medium">{tr("viz.windowEnds")}</span>
            <input
              type="date"
              aria-label={tr("viz.windowEnds")}
              value={end ?? ""}
              min={firstDay}
              max={newestDay}
              onChange={(e) => {
                setPlaying(false);
                setIndex(nowIndex);
                const v = e.target.value;
                setParams(v && v !== newestDay ? { end: v } : {}, { replace: true });
              }}
              className="min-h-9 rounded-lg border border-neutral-300 bg-white px-2 text-sm dark:border-neutral-700 dark:bg-neutral-900"
            />
            {!isLatest && (
              <button type="button" className="text-xs font-semibold text-blue-700 dark:text-blue-300"
                onClick={() => { setIndex(nowIndex); setParams({}, { replace: true }); }}>
                newest
              </button>
            )}
          </label>

        </section>

        <section aria-label="Layers" className="mt-4 border-t border-neutral-200 pt-3 dark:border-neutral-800">
          <Toggle label="3D extrusion" checked={is3d} onChange={() => set3d((v) => !v)} note="Height = PM2.5. Drag with the right mouse button (two fingers) to tilt and turn." />
          {is3d && <div className="pl-6"><Toggle label="Wireframe" checked={wireframe} onChange={() => setWireframe((v) => !v)} /></div>}
          <Toggle label="Particle flow" checked={particlesOn} onChange={() => setParticles((v) => !v)} note="Particles drift with the wind and fade: where the pollution is carried." />
          <Toggle label="Station pins" checked={pinsOn} onChange={() => setPins((v) => !v)} />
          <Toggle label="Wind vectors" checked={vectorsOn} onChange={() => setVectors((v) => !v)} note={windNote} />
        </section>

        <section aria-label="Statistics" className="mt-4 grid grid-cols-3 gap-2 border-t border-neutral-200 pt-3 text-center dark:border-neutral-800">
          {[
            ["Mean PM2.5", stats ? `${stats.mean.toFixed(0)}` : "–", "µg/m³"],
            ["Max PM2.5", stats ? `${stats.max}` : "–", "µg/m³"],
            ["Poor or worse", stats ? `${stats.poor.toLocaleString("en-IN")}` : "–", stats ? `cells (${((100 * stats.poor) / stats.n).toFixed(0)} % of AP)` : "cells"],
          ].map(([label, value, unit]) => (
            <div key={label} className="rounded-lg bg-neutral-50 p-2 dark:bg-neutral-800">
              <div className="text-[11px] text-neutral-500 dark:text-neutral-400">{label}</div>
              <div className="text-lg font-semibold tabular-nums">{value}</div>
              <div className="text-[10px] text-neutral-500 dark:text-neutral-400">{unit}</div>
            </div>
          ))}
          <p className="col-span-3 flex items-center gap-1 text-left text-[11px] text-neutral-500 dark:text-neutral-400">
            Statistics
            <Info label="Statistics">Over the 0.025° grid cells (~2.7 km) inside AP; "Poor or worse" = PM2.5 above {POOR} µg/m³ (CPCB, 24-h).</Info>
          </p>
        </section>

        <section aria-label="Legend" className="mt-4 border-t border-neutral-200 pt-3 text-sm dark:border-neutral-800">
          <h2 className="flex items-center gap-1 font-semibold">
            PM2.5 (µg/m³, CPCB 24-h breakpoints)
            <Info label="Surface">
              Daily estimate from the stations (distance weighting, drawn smooth by kriging); uncertain far from stations.
              {vectorsOn && " Wind arrows point where the air goes; light = calm, dark = 6+ m/s. Daily frames: the day's mean wind; forecast frames: the forecast hour."}
              {particlesOn && " Particle flow: each dark streak is a parcel of air carried by the wind (sped up)."}
            </Info>
          </h2>
          <div className="mt-2 h-3 rounded-sm" style={{ background: rampCss(LEGEND_MAX) }} aria-hidden="true" />
          <ul className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 text-xs">
            {BANDS.map(([range, name], i) => {
              const mid = [15, 45, 75, 105, 180, 260][i];
              return (
                <li key={name} className="flex items-center gap-1.5">
                  <span className="inline-block size-3 rounded-sm" style={{ background: `rgb(${rampColor(mid).join(",")})` }} aria-hidden="true" />
                  <span className="tabular-nums">{range}</span> <span className="text-neutral-500 dark:text-neutral-400">{catName(name)}</span>
                </li>
              );
            })}
          </ul>
          {is3d && <p className="mt-2 text-xs text-neutral-600 dark:text-neutral-400">Height: 10 µg/m³ = {(metres * 10) / 1000} km.</p>}
          <p className="mt-3 text-[11px] text-neutral-500 dark:text-neutral-400">
            Weather data by Open-Meteo.com.
          </p>
        </section>
      </aside>
    </div>
  );
}
