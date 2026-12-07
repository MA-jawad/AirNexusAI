import { Link } from "react-router-dom";
import { api } from "../api/client";
import { TypeIcon } from "../components/IndustryPanel";
import { useApi } from "../hooks/useApi";
import { useT, type Key } from "../i18n";
import { LEGEND_TYPES } from "../lib/industries";
import Info from "../components/Info";

function Section({ title, info, children }: { title: string; info?: React.ReactNode; children: React.ReactNode }) {
  return (
    <section className="rounded-2xl border border-neutral-200 bg-white p-4 sm:p-5 dark:border-neutral-800 dark:bg-neutral-900">
      <h2 className="flex items-center gap-1.5 text-lg font-semibold">
        {title}
        {info && <Info label={title}>{info}</Info>}
      </h2>
      <div className="mt-2 space-y-2 text-sm text-neutral-800 dark:text-neutral-200">{children}</div>
    </section>
  );
}

function MapButton({ to, children }: { to: string; children: React.ReactNode }) {
  return (
    <Link to={to} className="inline-flex min-h-11 items-center rounded-xl bg-blue-700 px-4 font-semibold text-white hover:bg-blue-800">
      {children}
    </Link>
  );
}

// Explore → Industries & satellite: what the map's expert layers show, where they come from,
// and buttons that open the map with the layer on (/map?layers=...).
export default function IndustriesInfoPage() {
  const t = useT();
  const set = useApi(() => api.industries(), []);
  const sites = set.data?.sites ?? [];
  const tier = (n: number) => sites.filter((s) => s.tier === n).length;
  const counts = new Map<string, number>();
  for (const s of sites) if (!s.renewable) counts.set(s.type, (counts.get(s.type) ?? 0) + 1);
  return (
    <div className="mx-auto max-w-4xl space-y-4 px-4 py-6">
      <h1 className="text-2xl font-bold tracking-tight">{t("explore.industries")}</h1>
      <Section title={t("info.ind.title")} info={<>{t("info.ind.what")} {t("layers.zoomNote")} {t("layers.clusterNote")} {t("info.ind.sources")}</>}>
        <p>{t("info.ind.short")}</p>
        {set.data && (
          <p className="font-medium">
            {t("info.ind.counts", { t1: tier(1), t2: tier(2), t3: tier(3), r: sites.filter((s) => s.renewable).length, c: set.data.clusters.length })}
          </p>
        )}
        {set.error && <p className="text-neutral-600">{t("info.ind.noData")}</p>}
        <ul className="grid grid-cols-1 gap-x-4 gap-y-1 sm:grid-cols-2">
          {LEGEND_TYPES.map((type) => (
            <li key={type} className="flex items-center gap-2">
              <TypeIcon type={type} size={18} />
              <span>{t(`ind.${type}` as Key)}</span>
              {counts.has(type) && <span className="ml-auto tabular-nums text-neutral-500">{counts.get(type)}</span>}
            </li>
          ))}
        </ul>
        {set.data && set.data.clusters.length > 0 && (
          <>
            <h3 className="pt-1 font-semibold">{t("info.ind.clusters")}</h3>
            <ul className="list-disc space-y-0.5 pl-5">
              {set.data.clusters.map((c) => (
                <li key={c.cluster_id}>
                  {t(`ind.cluster.${c.family}` as Key, { town: c.town })} · {t("ind.cluster.sites", { n: c.n_sites })}
                </li>
              ))}
            </ul>
          </>
        )}
        <MapButton to="/map?layers=industries">{t("info.ind.show")}</MapButton>
      </Section>
      <Section title={t("info.sat.title")} info={<>{t("info.sat.what")} {t("info.sat.fires")} {t("info.sat.sources")}</>}>
        <p>{t("info.sat.short")}</p>
        <div className="flex flex-wrap gap-2">
          <MapButton to="/map?layers=satellite">{t("info.sat.show")}</MapButton>
          <MapButton to="/map?layers=fires">{t("info.fires.show")}</MapButton>
        </div>
      </Section>
    </div>
  );
}
