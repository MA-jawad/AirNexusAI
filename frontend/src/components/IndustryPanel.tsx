import { useEffect } from "react";
import type { IndustryCluster, IndustrySite, Station } from "../api/types";
import { catName, useT, type Key } from "../i18n";
import { POLLUTANT_SOURCE, TYPE_STYLE } from "../lib/industries";
import { formatIST } from "../lib/time";

interface Props {
  site: IndustrySite;
  cluster: IndustryCluster | null;
  station: Station | undefined;
  /** Day of the PM2.5 estimate (IST). */
  day: string | null;
  onClose: () => void;
  onStation: (id: number) => void;
  top?: number;
  bottom?: number;
}

const FIELDS = ["type", "location", "name", "operator", "capacity_mw", "fuel", "status", "commissioning_year", "product"] as const;
const FIELD_KEY: Record<(typeof FIELDS)[number], Key> = {
  type: "ind.field.type",
  location: "ind.field.location",
  name: "ind.field.name",
  operator: "ind.operator",
  capacity_mw: "ind.capacity",
  fuel: "ind.fuel",
  status: "ind.status",
  commissioning_year: "ind.since",
  product: "ind.product",
};

export function TypeIcon({ type, size = 20 }: { type: IndustrySite["type"]; size?: number }) {
  const s = TYPE_STYLE[type];
  return (
    <svg width={size} height={size} viewBox="0 0 64 64" aria-hidden="true" className="shrink-0">
      <path d={s.path} fill={s.color} fillRule="evenodd" stroke="#fff" strokeWidth={3} paintOrder="stroke" />
    </svg>
  );
}

// Details card of one industrial site: what it is, what such sites typically emit, the
// nearest station, satellite NO2 there, and where every detail comes from.
export default function IndustryPanel({ site, cluster, station, day, onClose, onStation, top, bottom }: Props) {
  const t = useT();
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const typeName = t(`ind.${site.type}` as Key);
  const status = t(`ind.status.${site.status ?? "unknown"}` as Key);
  const rows: [Key, string][] = [];
  if (site.operator) rows.push(["ind.operator", site.operator]);
  if (site.capacity_mw != null) rows.push(["ind.capacity", `${Math.round(site.capacity_mw).toLocaleString("en-IN")} MW`]);
  if (site.fuel) rows.push(["ind.fuel", site.fuel]);
  if (!site.renewable) rows.push(["ind.status", status]);
  if (site.commissioning_year != null) rows.push(["ind.since", String(site.commissioning_year)]);
  if (site.product) rows.push(["ind.product", site.product]);
  if (site.area_km2 > 0) rows.push(["ind.area", `${site.area_km2} km²`]);
  const polKey = (site.renewable ? "pol.renewable" : `pol.${site.type}`) as Key;
  const polSource = site.renewable ? null : POLLUTANT_SOURCE[site.type];

  return (
    <aside
      aria-label={site.name ?? typeName}
      className="pointer-events-auto absolute inset-x-0 bottom-0 z-10 max-h-[55dvh] overflow-y-auto rounded-t-2xl bg-white shadow-2xl sm:inset-x-auto sm:bottom-3 sm:left-3 sm:max-h-none sm:w-96 sm:rounded-2xl"
      style={top != null ? { top } : bottom != null ? { bottom } : undefined}
    >
      <div className="sticky top-0 z-10 flex items-start gap-2 bg-white px-4 pb-2 pt-3">
        <TypeIcon type={site.type} size={28} />
        <div className="min-w-0 flex-1">
          <h2 className="text-base font-semibold leading-snug text-neutral-900">{site.name ?? t("ind.unnamed")}</h2>
          <p className="text-sm text-neutral-600">
            {typeName}
            {site.tier != null && ` · ${t(`ind.tier.${site.tier}` as Key)}`}
          </p>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="-mr-2 -mt-1 flex size-11 shrink-0 items-center justify-center rounded-full text-xl text-neutral-600 hover:bg-neutral-100"
          aria-label={t("ind.close")}
        >
          ×
        </button>
      </div>

      <div className="space-y-3 px-4 pb-4 text-sm text-neutral-800">
        {rows.length > 0 && (
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
            {rows.map(([k, v]) => (
              <div key={k} className="contents">
                <dt className="text-neutral-600">{t(k)}</dt>
                <dd className="min-w-0 break-words font-medium">{v}</dd>
              </div>
            ))}
          </dl>
        )}
        {site.renewable && <p className="text-neutral-700">{t("ind.renewable")}</p>}
        {cluster && (
          <p className="text-neutral-700">
            {t("ind.partOf", { cluster: t(`ind.cluster.${cluster.family}` as Key, { town: cluster.town }) })}
          </p>
        )}

        <section className="rounded-lg bg-neutral-50 p-2.5">
          <h3 className="text-xs font-semibold text-neutral-900">{t("ind.pollutants")}</h3>
          <p className="mt-0.5">{t(polKey)}</p>
          <p className="mt-1 text-[11px] text-neutral-600">
            {t("ind.pollutantsNote")}
            {polSource && <> {t("ind.source")}: {polSource}.</>}
          </p>
        </section>

        <div className="space-y-1.5">
          {station && (
            <p className="flex flex-wrap items-center gap-x-2">
              <span>{t("ind.nearestStation", { name: `${station.city} · ${station.station}`, km: site.nearest_station_km })}</span>
              <button type="button" onClick={() => onStation(station.id)} className="min-h-9 font-semibold text-blue-800 hover:underline">
                {t("ind.openStation")}
              </button>
            </p>
          )}
          {site.no2_ratio != null && (
            <p>
              {t("ind.no2", { r: site.no2_ratio.toFixed(1) })}
              <span className="block text-[11px] text-neutral-600">{t("ind.no2Note")}</span>
            </p>
          )}
          {site.pm25 != null && site.category && day && (
            <p>{t("ind.pm25", { day: formatIST(`${day}T06:30:00Z`, "day"), v: Math.round(site.pm25), cat: catName(site.category) })}</p>
          )}
        </div>

        <details className="text-xs text-neutral-700">
          <summary className="cursor-pointer select-none font-semibold">{t("ind.sources")}</summary>
          <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5">
            {FIELDS.filter((f) => site.sources[f]).map((f) => (
              <div key={f} className="contents">
                <dt className="text-neutral-600">{t(FIELD_KEY[f])}</dt>
                <dd className="min-w-0 break-words">{site.sources[f]}</dd>
              </div>
            ))}
          </dl>
          <p className="mt-1">OSM: {site.osm_id}</p>
        </details>
        <p className="text-[11px] leading-snug text-neutral-600">{t("ind.incomplete")}</p>
      </div>
    </aside>
  );
}
