import * as maplibregl from "maplibre-gl";
import { useState } from "react";
import { Map as MapLibre, Marker } from "react-map-gl/maplibre";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { NewsItem } from "../api/types";
import { useApi } from "../hooks/useApi";
import { catName, tr, useT, type Key } from "../i18n";
import { AP_BOUNDS, BASEMAP_STYLE } from "../lib/basemap";
import { formatIST } from "../lib/time";
import { STRINGS } from "../i18n/strings";
import Info from "../components/Info";

const KINDS: { key: "all" | "news" | "update"; label: Key }[] = [
  { key: "all", label: "news.all" },
  { key: "update", label: "news.updates" },
  { key: "news", label: "news.news" },
];

/** An update's title and detail in the chosen language, from its template and values. */
function updateText(i: NewsItem): { title: string; detail: string | null } {
  if (!i.template || !(`upd.${i.template}.title` in STRINGS)) return { title: i.title, detail: i.detail };
  const v: Record<string, string> = {};
  for (const [k, val] of Object.entries(i.params)) {
    if (k.endsWith("_utc")) v[k.slice(0, -4)] = `${formatIST(val, "dayTime")} IST`;
    else if (k === "day_date") v.day = formatIST(`${val}T06:30:00Z`, "day");
    else if (k === "cat") v.cat = catName(val);
    else v[k] = val;
  }
  const detailKey = `upd.${i.template}.detail`;
  let detail = detailKey in STRINGS ? tr(detailKey as Key, v) : null;
  if (i.template === "paused" && v.cams) detail = `${detail ?? ""}${tr("upd.paused.cams")}`;
  return { title: tr(`upd.${i.template}.title` as Key, v), detail };
}

const BADGES: Record<NewsItem["category"], { cls: string; pin: string }> = {
  feed: { cls: "bg-amber-100 text-amber-950", pin: "#b45309" },
  aqi: { cls: "bg-red-100 text-red-950", pin: "#b91c1c" },
  station: { cls: "bg-slate-200 text-slate-900", pin: "#475569" },
  fire: { cls: "bg-orange-100 text-orange-950", pin: "#c2410c" },
  forecast: { cls: "bg-violet-100 text-violet-950", pin: "#6d28d9" },
  news: { cls: "bg-blue-100 text-blue-950", pin: "#1d4ed8" },
};

/** Small map of the items that have a place: one pin each, numbered as in the list. */
function PinMap({ items }: { items: (NewsItem & { n: number })[] }) {
  return (
    <div className="h-64 overflow-hidden rounded-2xl border border-neutral-200 sm:h-80 dark:border-neutral-800">
      <MapLibre
        mapLib={maplibregl}
        initialViewState={{ bounds: AP_BOUNDS, fitBoundsOptions: { padding: 12 } }}
        mapStyle={BASEMAP_STYLE}
        style={{ width: "100%", height: "100%" }}
        dragRotate={false}
        touchPitch={false}
      >
        {items.map((i) => (
          <Marker key={i.id} longitude={i.lon!} latitude={i.lat!} anchor="center">
            <a
              href={`#${i.id}`}
              title={i.title}
              className="flex size-6 items-center justify-center rounded-full border-2 border-white text-[11px] font-bold text-white shadow"
              style={{ backgroundColor: BADGES[i.category].pin }}
            >
              {i.n}
            </a>
          </Marker>
        ))}
      </MapLibre>
    </div>
  );
}

// News & Updates: automatic updates from our own data (live feed, Poor AQI, new or silent
// stations, big fire days, forecast warnings) and air-pollution headlines about AP from
// news feeds (headline, source, time and link only). Filters: type and district.
export default function NewsPage() {
  const [kind, setKind] = useState<"all" | "news" | "update">("all");
  const [district, setDistrict] = useState("");
  const t = useT();
  const data = useApi(
    () => api.news({ type: kind === "all" ? undefined : kind, district: district || undefined }),
    [kind, district],
  );
  const items = (data.data?.items ?? []).map((i, k) => ({ ...i, n: k + 1 }));
  const placed = items.filter((i) => i.lat != null && i.lon != null);
  const newsCount = items.filter((i) => i.type === "news").length;

  return (
    <div className="mx-auto max-w-6xl px-4 py-8">
      <h1 className="flex items-center gap-2 text-3xl font-bold tracking-tight">
        {t("news.title")}
        <Info label={t("news.title")}>{t("news.lead")}</Info>
      </h1>

      <div className="mt-5 flex flex-wrap items-center gap-3">
        <div role="group" aria-label={t("news.type")} className="inline-flex rounded-lg bg-neutral-200/70 p-0.5 dark:bg-neutral-800">
          {KINDS.map((k) => (
            <button key={k.key} type="button" aria-pressed={kind === k.key} onClick={() => setKind(k.key)}
              className={`min-h-11 rounded-md px-4 text-sm font-semibold sm:min-h-9 ${
                kind === k.key ? "bg-white text-neutral-900 shadow dark:bg-neutral-700 dark:text-white" : "text-neutral-600 dark:text-neutral-300"
              }`}>
              {t(k.label)}
            </button>
          ))}
        </div>
        <label className="flex items-center gap-2 text-sm">
          <span className="font-semibold">{t("news.district")}</span>
          <select value={district} onChange={(e) => setDistrict(e.target.value)}
            className="min-h-11 rounded-lg border border-neutral-300 bg-white px-2 text-sm sm:min-h-9 dark:border-neutral-700 dark:bg-neutral-900">
            <option value="">{t("news.allAp")}</option>
            {(data.data?.districts ?? []).map((d) => <option key={d} value={d}>{d}</option>)}
          </select>
        </label>
      </div>

      <div className="mt-5 grid gap-6 lg:grid-cols-[1fr_22rem]">
        <section aria-label={t("news.title")} className={data.loading ? "opacity-60" : ""}>
          {data.error && <p role="alert" className="text-sm text-red-700">{t("news.error")}</p>}
          {!data.error && data.data && items.length === 0 && (
            <p className="text-sm text-neutral-600 dark:text-neutral-400">{t("news.nothing")}</p>
          )}
          <ol data-exempt-text="" className="space-y-3">
            {items.map((i) => {
              const b = BADGES[i.category];
              const text = i.type === "update" ? updateText(i) : { title: i.title, detail: null };
              return (
                <li key={i.id} id={i.id} className="scroll-mt-20 rounded-2xl border border-neutral-200 bg-white p-4 dark:border-neutral-800 dark:bg-neutral-900">
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    <span className="flex size-5 items-center justify-center rounded-full text-[10px] font-bold text-white"
                      style={{ backgroundColor: b.pin }} aria-hidden="true">{i.lat != null ? i.n : ""}</span>
                    <span className={`rounded-md px-1.5 py-0.5 font-semibold ${b.cls}`}>{i.type === "news" ? t("news.badge.news") : t("news.update", { what: t(`news.badge.${i.category}` as Key) })}</span>
                    <time className="text-neutral-600 dark:text-neutral-400" dateTime={i.time_utc}>{formatIST(i.time_utc, "dayTime")} IST</time>
                    {i.district && <span className="text-neutral-600 dark:text-neutral-400">· {i.district}</span>}
                  </div>
                  <h2 className="mt-1.5 font-semibold leading-snug">
                    {i.link ? (
                      <a href={i.link} target="_blank" rel="noopener noreferrer nofollow" className="text-blue-800 hover:underline dark:text-blue-300">
                        {text.title}
                      </a>
                    ) : (
                      text.title
                    )}
                  </h2>
                  {text.detail && <p className="mt-1 text-sm text-neutral-700 dark:text-neutral-300">{text.detail}</p>}
                  <p className="mt-1 text-xs text-neutral-500 dark:text-neutral-400">
                    {i.type === "update" ? t("news.ours") : i.source}
                    {i.category === "feed" && (
                      <> · <Link to="/map" className="text-blue-800 underline-offset-2 hover:underline dark:text-blue-300">{t("news.openMap")}</Link></>
                    )}
                  </p>
                </li>
              );
            })}
          </ol>
          {data.data && kind !== "update" && newsCount === 0 && (
            <p className="mt-4 rounded-2xl border border-dashed border-neutral-300 p-4 text-sm text-neutral-600 dark:border-neutral-700 dark:text-neutral-400">
              {t("news.empty", { where: district || "AP" })}
            </p>
          )}
        </section>
        <aside className="lg:sticky lg:top-4 lg:self-start">
          <PinMap items={placed} />
          <p className="mt-2 flex flex-wrap items-center gap-x-1 text-xs leading-snug text-neutral-500 dark:text-neutral-400">
            {t("news.creditShort")}{" "}
            <a href="https://www.gdeltproject.org/" target="_blank" rel="noreferrer" className="underline">gdeltproject.org</a>
            <Info label={t("news.title")}>{t("news.pins")} {t("news.credit")}</Info>
          </p>
        </aside>
      </div>
    </div>
  );
}
