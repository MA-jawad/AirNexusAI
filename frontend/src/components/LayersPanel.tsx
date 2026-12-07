import { useState } from "react";
import { Link } from "react-router-dom";
import { useT, type Key } from "../i18n";
import type { FireCollection, Heatmap, SatelliteCollection, SatelliteProduct, WindField } from "../api/types";
import { PRODUCTS, SAT_RAMP_CSS } from "../lib/satellite";
import { formatIST } from "../lib/time";
import { compass, WIND_MAX, windRampCss } from "../lib/wind";
import { rampCss } from "../lib/heatmap";
import { LEGEND_TYPES, RENEWABLE_TYPES } from "../lib/industries";
import { TypeIcon } from "./IndustryPanel";
import Info from "./Info";

const DATE = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

/** "29 Jan 2026" from an IST date "2026-01-29". */
function dateText(date: string): string {
  return DATE.format(new Date(`${date}T00:00:00Z`));
}

const LEGEND_MAX = 150;
const TICKS = [0, 30, 60, 90, 120, 150];

interface Props {
  /** Smooth estimated-PM2.5 surface switch. */
  heatmap: boolean;
  onHeatmap: () => void;
  loading: boolean;
  error: string | undefined;
  /** The surface on the map (null: none for the chosen day). */
  data: Heatmap | null;
  /** The IST date the time bar points at (null: latest). */
  wanted: string | null;
  /** Zoomed in on a city with a street-scale surface. */
  cityShown?: boolean;
  /** Industries layer switch, and its renewables (solar, wind, hydro) switch. */
  industries: boolean;
  onIndustries: () => void;
  renewables?: boolean;
  onRenewables?: () => void;
  /** Forecast view: only the wind switch applies (the surface is the current day's). */
  forecastView: boolean;
  /** Wind vectors switch and the field shown. */
  wind: boolean;
  onWind: () => void;
  windData: WindField | null;
  windError: string | undefined;
  /** NASA FIRMS fires and satellite columns (Earth Engine), for `layerDay`. */
  fires: boolean;
  onFires: () => void;
  firesData: FireCollection | null;
  firesError: string | undefined;
  satellite: boolean;
  onSatellite: () => void;
  satProduct: SatelliteProduct;
  onSatProduct: (p: SatelliteProduct) => void;
  satData: SatelliteCollection | null;
  satError: string | undefined;
  layerDay: string | null;
  /** Street-level city surface (Vijayawada) switch. */
  street: boolean;
  onStreet: () => void;
  /** Start with "More layers" open (a link switched a layer on). */
  moreOpen?: boolean;
}

/** The PM2.5 surface's colour scale with its ticks. */
function Ramp() {
  const t = useT();
  return (
    <>
      <div className="h-2.5 rounded-sm" style={{ background: rampCss(LEGEND_MAX) }} role="img"
        aria-label={t("layers.scaleAria")} />
      <div className="relative h-3.5 text-[10px] text-neutral-600" aria-hidden="true">
        {TICKS.map((t) => (
          <span key={t} className="absolute -translate-x-1/2 first:translate-x-0 last:-translate-x-full"
            style={{ left: `${(100 * t) / LEGEND_MAX}%` }}>
            {t === LEGEND_MAX ? `${t}+` : t}
          </span>
        ))}
      </div>
    </>
  );
}

const note = "pb-1.5 text-[11px] leading-snug text-neutral-600";

function FiresNote({ data, error, day }: { data: FireCollection | null; error: string | undefined; day: string | null }) {
  const t = useT();
  if (error) return <p className={note}>{t(error.startsWith("503") ? "layers.fires.none" : "layers.fires.error")}</p>;
  if (!data) return <p className={note}>{t("common.loading")}</p>;
  const when = data.date ? dateText(data.date) : day ? dateText(day) : t("layers.thisDay");
  return (
    <p className={`${note} flex items-center gap-1`}>
      {t("layers.fires.count", { n: data.count, ap: data.count_in_ap, day: when })}
      <Info label={t("layers.fires")}>{t("layers.fires.info")}</Info>
    </p>
  );
}

function SatNote({ data, error, day }: { data: SatelliteCollection | null; error: string | undefined; day: string | null }) {
  const t = useT();
  if (error)
    return <p className={note}>{error.startsWith("503") ? t("layers.sat.none") : t("layers.sat.noDay", { day: day ? dateText(day) : t("layers.thisDay") })}</p>;
  if (!data) return <p className={note}>{t("common.loading")}</p>;
  const fmt = (v: number) => v.toLocaleString("en-IN", { maximumSignificantDigits: 3 });
  return (
    <div className="pb-1.5">
      <div className="flex items-center gap-2 text-[10px] text-neutral-600">
        {fmt(data.value_p2)}
        <span className="h-2 flex-1 rounded-sm" style={{ background: SAT_RAMP_CSS }} aria-hidden="true" />
        {fmt(data.value_p98)} {data.unit}
      </div>
      <p className="flex items-center gap-1 pt-0.5 text-[11px] leading-snug text-neutral-600">
        {data.name}, {dateText(data.date)}
        <Info label={t("layers.satellite")}>{t("layers.sat.info", { n: data.cells_with_value })}</Info>
      </p>
    </div>
  );
}

function WindLegend({ data, error }: { data: WindField | null; error: string | undefined }) {
  const t = useT();
  if (error) return <p className={note}>{t("layers.wind.none")}</p>;
  if (!data) return <p className={note}>{t("common.loading")}</p>;
  const when =
    data.mode === "day" && data.date
      ? t("layers.wind.day", { day: dateText(data.date) })
      : data.time_utc
        ? `${data.mode === "forecast" ? t("layers.wind.forecastAt") : ""}${formatIST(data.time_utc, "dayTime")} IST`
        : "";
  return (
    <div className="pb-1.5">
      <div className="flex items-center gap-2 text-[10px] text-neutral-600">
        {t("layers.wind.calm")}
        <span className="h-2 flex-1 rounded-sm" style={{ background: windRampCss() }} aria-hidden="true" />
        {WIND_MAX}+ m/s
      </div>
      <p className="flex flex-wrap items-center gap-x-1 pt-0.5 text-[11px] leading-snug text-neutral-700">
        {data.mean && <strong>{t("layers.wind.mean", { dir: compass(data.mean.direction), v: data.mean.speed.toFixed(1) })}</strong>}
        <span>{when}</span>
        <Info label={t("layers.wind")}>
          {t("layers.wind.info", { source: data.source.startsWith("ERA5") ? t("layers.wind.era5") : t("layers.wind.model") })}
        </Info>
      </p>
    </div>
  );
}

// Map layers (docs/ux_v2.md). Simple by default: the smooth PM2.5 surface with its colour
// scale (the AQI dots and their legend sit above). Everything else is behind one "More layers"
// button: industries, wind, fires, satellite, the street-level city surface, and a link to the
// 3D view.
export default function LayersPanel({ heatmap, onHeatmap, loading, error, data, wanted, cityShown = false, street, onStreet, industries, onIndustries, renewables = false, onRenewables, forecastView, wind, onWind, windData, windError, fires, onFires, firesData, firesError, satellite, onSatellite, satProduct, onSatProduct, satData, satError, layerDay, moreOpen = false }: Props) {
  const [more, setMore] = useState(moreOpen);
  const t = useT();
  const onCount = [industries && !forecastView, wind, fires, satellite, street && !forecastView].filter(Boolean).length;
  let detail: string;
  const noEstimate = Boolean(error && !loading);
  if (noEstimate) detail = t("layers.noEstimate", { day: wanted ? dateText(wanted) : t("layers.thisDay") });
  else if (data) {
    detail = `${t("layers.detail", { day: dateText(data.date), n: data.n_stations })} ${t("layers.uncertain")}`;
    if (data.satellite_day) detail += " " + t("estimate.satellite", { day: dateText(data.satellite_day) });
    if (data.weather_forecast) detail += " " + t("estimate.weatherForecast");
  }
  else detail = t("common.loading");
  const row = "flex min-h-9 cursor-pointer items-center gap-2 text-xs font-semibold text-neutral-800";
  // "More layers": on the PM2.5 row (one row less on phones), or alone in the forecast view.
  const moreButton = (
    <button type="button" aria-expanded={more} onClick={() => setMore((m) => !m)}
      className="ml-auto flex min-h-9 shrink-0 items-center gap-1.5 rounded-lg px-1 text-xs font-semibold text-blue-800">
      {t("layers.more")}
      {onCount > 0 && <span className="rounded-full bg-blue-100 px-1.5 text-[11px] text-blue-900">{t("layers.moreOn", { n: onCount })}</span>}
      <span aria-hidden="true" className="text-neutral-500">{more ? "▲" : "▼"}</span>
    </button>
  );
  return (
    <section aria-label={t("layers.aria")} className="pointer-events-auto max-h-[60vh] overflow-y-auto rounded-xl bg-white/95 px-3 py-1.5 shadow">
      {!forecastView && (
        <>
          <div className="flex items-center gap-2">
            <label className={row}>
              <input type="checkbox" className="size-4 accent-blue-700" checked={heatmap} onChange={onHeatmap} />
              <span>
                {t("layers.surface")}<span className="hidden sm:inline">{t("layers.surfaceLong")}</span>
                {heatmap && data && <span className="font-normal text-neutral-500"> · {data.date.slice(8)}/{data.date.slice(5, 7)}</span>}
              </span>
            </label>
            <Info label={t("layers.surface")}>{detail}</Info>
            {moreButton}
          </div>
          {heatmap && (
            <div className="pb-1.5">
              <Ramp />
              {noEstimate && <p className="pt-0.5 text-[11px] leading-snug text-neutral-700">{t("layers.noEstimateShort")}</p>}
              {data?.satellite_day && (
                <p className="pt-0.5 text-[11px] leading-snug text-neutral-700">
                  {t("estimate.satellite", { day: dateText(data.satellite_day) })}
                </p>
              )}
              {cityShown && (
                <p className="flex items-center gap-1 pt-0.5 text-[11px] font-semibold leading-snug text-neutral-700">
                  {t("layers.cityShort")}
                  <Info label={t("layers.street")}>{t("layers.cityNote")}</Info>
                </p>
              )}
            </div>
          )}
        </>
      )}
      {forecastView && <div className="flex">{moreButton}</div>}
      {more && (
        <div className="border-t border-neutral-200 pt-1">
          {!forecastView && (
            <>
              <label className={row}>
                <input type="checkbox" className="size-4 accent-blue-700" checked={industries} onChange={onIndustries} />
                <span>{t("layers.industries")}</span>
              </label>
              {industries && <IndustryLegend open={window.matchMedia("(min-width: 640px)").matches} renewables={renewables} onRenewables={onRenewables} />}
            </>
          )}
          <label className={row}>
            <input type="checkbox" className="size-4 accent-blue-700" checked={wind} onChange={onWind} />
            <span>{t("layers.wind")}{forecastView && <span className="font-normal text-neutral-500">{t("layers.windForecast")}</span>}</span>
          </label>
          {wind && <WindLegend data={windData} error={windError} />}
          <label className={row}>
            <input type="checkbox" className="size-4 accent-blue-700" checked={fires} onChange={onFires} />
            <span>{t("layers.fires")}</span>
          </label>
          {fires && <FiresNote data={firesData} error={firesError} day={layerDay} />}
          <div className="flex min-h-9 items-center gap-2">
            <label className="flex cursor-pointer items-center gap-2 text-xs font-semibold text-neutral-800">
              <input type="checkbox" className="size-4 accent-blue-700" checked={satellite} onChange={onSatellite} />
              {t("layers.satellite")}
            </label>
            {satellite && (
              <select
                aria-label="Satellite product"
                value={satProduct}
                onChange={(e) => onSatProduct(e.target.value as SatelliteProduct)}
                className="ml-auto min-h-8 rounded-md border border-neutral-300 bg-white px-1.5 text-xs text-neutral-900"
              >
                {PRODUCTS.map((p) => <option key={p.key} value={p.key}>{p.label}</option>)}
              </select>
            )}
          </div>
          {satellite && <SatNote data={satData} error={satError} day={layerDay} />}
          {!forecastView && (
            <label className={row}>
              <input type="checkbox" className="size-4 accent-blue-700" checked={street} onChange={onStreet} />
              <span>{t("layers.street")}</span>
            </label>
          )}
          <Link to="/explore/visualization" className="flex min-h-9 items-center text-xs font-semibold text-blue-800 hover:underline">
            {t("layers.3d")} →
          </Link>
          <Link to="/explore/industries" className="flex min-h-9 items-center text-xs text-blue-800 hover:underline">
            {t("layers.about")} →
          </Link>
        </div>
      )}
    </section>
  );
}

/** Industry types with their icons, the zoom and cluster rules, and the renewables switch. */
function IndustryLegend({ open, renewables, onRenewables }: { open: boolean; renewables: boolean; onRenewables?: () => void }) {
  const t = useT();
  return (
    <div className="pb-1.5 pl-6 text-[11px] text-neutral-700">
      <details open={open}>
        <summary className="min-h-8 cursor-pointer select-none py-1 font-semibold">
          {t("layers.legend")}{" "}
          <Info label={t("layers.industries")}>
            {t("layers.industriesInfo")} {t("layers.zoomNote")} {t("layers.clusterNote")} {t("layers.osmNote")}
          </Info>
        </summary>
        <ul className="grid grid-cols-2 gap-x-2 gap-y-0.5">
          {LEGEND_TYPES.map((type) => (
            <li key={type} className="flex items-center gap-1.5 leading-tight">
              <TypeIcon type={type} size={16} />
              <span>{t(`ind.${type}` as Key)}</span>
            </li>
          ))}
        </ul>
      </details>
      <label className="flex min-h-9 cursor-pointer items-center gap-2 font-semibold text-neutral-800">
        <input type="checkbox" className="size-4 accent-blue-700" checked={renewables} onChange={onRenewables} />
        <span className="flex items-center gap-1">
          {RENEWABLE_TYPES.map((type) => <TypeIcon key={type} type={type} size={14} />)}
          {t("layers.renewables")}
        </span>
      </label>
    </div>
  );
}
