import { useMemo } from "react";
import { Link, Navigate, useLocation } from "react-router-dom";
import { api } from "../api/client";
import { stationDataOld } from "../components/CamsNote";
import HealthAdvice from "../components/HealthAdvice";
import { catName, useT } from "../i18n";
import { categoryForPm25 } from "../lib/health";
import MiniMap from "../components/MiniMap";
import { useApi } from "../hooks/useApi";
import { categoryOf } from "../lib/aqi";
import { surfaceOf } from "../lib/heatmap";
import { ago, formatIST } from "../lib/time";
import Info from "../components/Info";

// Links from before the site had pages (/?station=…, /?view=12, /?route=1…) open the map.
const MAP_PARAMS = ["station", "view", "route", "from", "to"];

function Stat({ label, children, note }: { label: string; children: React.ReactNode; note?: React.ReactNode }) {
  return (
    <div className="rounded-2xl border border-neutral-200 bg-white p-4 dark:border-neutral-800 dark:bg-neutral-900">
      <div className="text-xs font-medium uppercase tracking-wide text-neutral-500 dark:text-neutral-400">{label}</div>
      <div className="mt-1 text-2xl font-semibold tabular-nums">{children}</div>
      {note && <div className="mt-1 text-xs text-neutral-600 dark:text-neutral-400">{note}</div>}
    </div>
  );
}

export default function HomePage() {
  const { search } = useLocation();
  const stations = useApi(() => api.stations(), []);
  const status = useApi(() => api.status(), []);
  const heatmap = useApi(() => api.heatmap(), []);
  const feedOld = stationDataOld(status.data?.latest_data_utc);
  const t = useT();
  const cams = useApi(() => (feedOld ? api.cams() : Promise.resolve(undefined)), [feedOld]);
  const surface = useMemo(() => (heatmap.data ? surfaceOf(heatmap.data) : null), [heatmap.data]);

  const list = stations.data?.stations ?? [];
  const active = list.filter((s) => s.aqi_current && s.latest?.aqi != null);
  const meanAqi = active.length ? Math.round(active.reduce((a, s) => a + s.latest!.aqi!, 0) / active.length) : null;
  const worst = active.reduce<(typeof active)[number] | null>((w, s) => (w == null || s.latest!.aqi! > w.latest!.aqi! ? s : w), null);
  const cat = meanAqi != null ? categoryOf(meanAqi) : null;
  const st = status.data;

  const q = new URLSearchParams(search);
  if (MAP_PARAMS.some((k) => q.has(k))) return <Navigate to={`/map${search}`} replace />;

  return (
    <div className="mx-auto max-w-6xl px-4 py-8 sm:py-12">
      <section className="grid items-center gap-8 lg:grid-cols-[1fr_1.1fr]">
        <div>
          <h1 className="text-3xl font-bold leading-tight tracking-tight sm:text-4xl">
            {t("home.title")}
          </h1>
          <p className="mt-4 flex items-center gap-1.5 text-base text-neutral-700 dark:text-neutral-300">
            {t("home.leadShort")}
            <Info label={t("home.title")}>{t("home.lead")}</Info>
          </p>
          <div className="mt-6 flex flex-wrap gap-3">
            <Link
              to="/trip"
              className="inline-flex min-h-11 items-center rounded-xl bg-blue-700 px-5 font-semibold text-white shadow hover:bg-blue-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-700"
            >
              {t("home.openMapRoute")}
            </Link>
            <Link
              to="/explore/forecast"
              className="inline-flex min-h-11 items-center rounded-xl border border-neutral-300 px-5 font-semibold text-neutral-800 hover:bg-neutral-100 dark:border-neutral-700 dark:text-neutral-100 dark:hover:bg-neutral-800"
            >
              {t("home.seeForecast")}
            </Link>
          </div>
        </div>
        <Link
          to="/map"
          aria-label={t("home.openMapLabel")}
          className="group relative block aspect-[4/3] overflow-hidden rounded-2xl border border-neutral-200 shadow-sm dark:border-neutral-800"
        >
          <MiniMap stations={list} surface={surface} />
          <span className="pointer-events-none absolute bottom-6 left-3 rounded-lg bg-white/95 px-3 py-1.5 text-sm font-semibold text-blue-800 shadow group-hover:bg-white">
            {t("home.openMap")}
          </span>
          {heatmap.data && (
            <span className="pointer-events-none absolute left-3 top-3 rounded-lg bg-white/90 px-2 py-1 text-xs text-neutral-700 shadow">
              {t("home.miniCaption", { day: formatIST(`${heatmap.data.date}T06:30:00Z`, "day") })}
            </span>
          )}
        </Link>
      </section>

      <section aria-label={t("home.rightNow")} className="mt-10 grid gap-4 sm:grid-cols-3">
        <Stat
          label={t("home.active")}
          note={st ? t("home.activeNote", { n: list.length }) : undefined}
        >
          {st ? st.stations_active : "–"}
        </Stat>
        <Stat
          label={t("home.meanAqi")}
          note={
            worst
              ? t("home.meanAqiNote", { city: worst.city, aqi: worst.latest!.aqi_display ?? worst.latest!.aqi! })
              : undefined
          }
        >
          {meanAqi != null && cat ? (
            <span className="flex items-center gap-2">
              {meanAqi}
              <span className="rounded-md px-2 py-0.5 text-sm font-semibold" style={{ background: cat.color, color: cat.ink }}>
                {catName(cat.name)}
              </span>
            </span>
          ) : (
            "–"
          )}
        </Stat>
        <Stat
          label={t("home.lastUpdate")}
          note={
            st?.latest_data_age_hours != null
              ? `${ago(st.latest_data_age_hours)}${st.feed_delayed ? t("home.paused") : ""}`
              : undefined
          }
        >
          <span className="text-xl">{st?.latest_data_utc ? `${formatIST(st.latest_data_utc, "dayTime")} IST` : "–"}</span>
        </Stat>
      </section>

      {(() => {
        // Health advice for the level people are in now: the stations' mean AQI while the
        // feed is live, else the CAMS model estimate (labelled as such).
        const camsMean = cams.data && !cams.error && cams.data.stations.length
          ? cams.data.stations.reduce((a, s) => a + s.pm25, 0) / cams.data.stations.length
          : null;
        if (feedOld && camsMean != null) {
          const c = categoryForPm25(camsMean);
          return <div className="mt-4"><HealthAdvice category={c} basis={t("health.basis.cams", { cat: catName(c), v: Math.round(camsMean) })} /></div>;
        }
        if (!feedOld && cat) {
          return <div className="mt-4"><HealthAdvice category={cat.name} basis={t("health.basis.stations", { cat: catName(cat.name) })} /></div>;
        }
        return null;
      })()}

      <section aria-label={t("home.whatHere")} className="mt-10 grid gap-4 sm:grid-cols-3">
        {[
          { to: "/map", title: t("nav.map"), text: t("home.card.map") },
          { to: "/explore/forecast", title: t("nav.forecast"), text: t("home.card.forecast") },
          { to: "/explore/data", title: t("nav.explore"), text: t("home.card.explore") },
        ].map((c) => (
          <Link key={c.to} to={c.to}
            className="rounded-2xl border border-neutral-200 bg-white p-4 hover:border-blue-300 hover:shadow-sm dark:border-neutral-800 dark:bg-neutral-900 dark:hover:border-blue-700">
            <h2 className="font-semibold text-blue-800 dark:text-blue-300">{c.title} →</h2>
            <p className="mt-1 text-sm text-neutral-700 dark:text-neutral-300">{c.text}</p>
          </Link>
        ))}
      </section>
    </div>
  );
}
