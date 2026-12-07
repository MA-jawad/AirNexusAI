import { Link } from "react-router-dom";
import { useT, type Key } from "../i18n";

// Explore (docs/ux_v2.md): the expert pages, one card each.
const CARDS: { to: string; title: Key; text: Key }[] = [
  { to: "/explore/forecast", title: "explore.forecast", text: "explore.forecast.text" },
  { to: "/explore/visualization", title: "explore.viz", text: "explore.viz.text" },
  { to: "/explore/data", title: "explore.data", text: "explore.data.text" },
  { to: "/explore/industries", title: "explore.industries", text: "explore.industries.text" },
  { to: "/explore/about", title: "explore.about", text: "explore.about.text" },
  { to: "/explore/privacy", title: "explore.privacy", text: "explore.privacy.text" },
];

export default function ExploreHub() {
  const t = useT();
  return (
    <div className="mx-auto max-w-4xl px-4 py-6 sm:py-10">
      <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">{t("nav.explore2")}</h1>
      <p className="mt-2 text-neutral-700 dark:text-neutral-300">{t("explore.lead")}</p>
      <ul className="mt-6 grid gap-3 sm:grid-cols-2">
        {CARDS.map((c) => (
          <li key={c.to}>
            <Link to={c.to}
              className="block h-full rounded-2xl border border-neutral-200 bg-white p-4 hover:border-blue-300 hover:shadow-sm dark:border-neutral-800 dark:bg-neutral-900 dark:hover:border-blue-700">
              <h2 className="font-semibold text-blue-800 dark:text-blue-300">{t(c.title)} →</h2>
              <p className="mt-1 text-sm text-neutral-700 dark:text-neutral-300">{t(c.text)}</p>
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** "← Explore" above an Explore page (not on the full-screen visualization). */
export function BackToExplore() {
  const t = useT();
  return (
    <div className="mx-auto max-w-6xl px-4 pt-3">
      <Link to="/explore" className="inline-flex min-h-9 items-center text-sm font-semibold text-blue-800 hover:underline dark:text-blue-300">
        ← {t("nav.explore2")}
      </Link>
    </div>
  );
}
