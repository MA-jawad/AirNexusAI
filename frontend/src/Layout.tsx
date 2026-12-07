import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import { useState, useEffect, type ReactNode } from "react";
import AskAir, { ChatIcon } from "./components/AskAir";
import StatusBanner from "./components/StatusBanner";
import { useLang, useT, type Key } from "./i18n";
import { useTheme } from "./lib/theme";

// Five top-level pages (docs/ux_v2.md); the expert pages live under Explore.
const PAGES: { to: string; label: Key; icon: ReactNode; end?: boolean }[] = [
  { to: "/", label: "nav.home", end: true, icon: <path d="M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6h-6v6H4a1 1 0 0 1-1-1z" /> },
  { to: "/map", label: "nav.map", icon: <path d="M9 4L3 6v14l6-2 6 2 6-2V4l-6 2-6-2zM9 4v14M15 6v14" /> },
  { to: "/trip", label: "nav.trip", icon: <><circle cx="6" cy="18" r="2.5" /><circle cx="18" cy="6" r="2.5" /><path d="M8.5 18H15a3 3 0 0 0 0-6H9a3 3 0 0 1 0-6h6.5" /></> },
  { to: "/news", label: "nav.news.short", icon: <path d="M4 5h13v14H6a2 2 0 0 1-2-2zM17 9h3v8a2 2 0 0 1-2 2M7 9h7M7 13h7M7 17h4" /> },
  { to: "/explore", label: "nav.explore2", icon: <><circle cx="12" cy="12" r="9" /><path d="M15.5 8.5l-2 5-5 2 2-5z" /></> },
];

// Pages that fill the screen and scroll inside themselves.
const FULL_HEIGHT = new Set(["/map", "/trip", "/explore/visualization"]);

const TITLES: Record<string, string> = {
  "/": "AP Air Quality",
  "/map": "Map · AP Air Quality",
  "/trip": "Plan a trip · AP Air Quality",
  "/news": "News & Updates · AP Air Quality",
  "/explore": "Explore · AP Air Quality",
  "/explore/forecast": "Forecast · AP Air Quality",
  "/explore/visualization": "Visualization · AP Air Quality",
  "/explore/data": "Data Explorer · AP Air Quality",
  "/explore/industries": "Industries & satellite · AP Air Quality",
  "/explore/about": "About & methods · AP Air Quality",
  "/explore/privacy": "Privacy & Terms · AP Air Quality",
};

function SunMoon({ dark }: { dark: boolean }) {
  return dark ? (
    <svg viewBox="0 0 24 24" className="size-5" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />
    </svg>
  ) : (
    <svg viewBox="0 0 24 24" className="size-5" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
      <path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" />
    </svg>
  );
}

// Every page: a top bar (logo, the five pages on wider screens, language, theme) with the
// data-freshness strip under it, the page below, and on phones a bottom bar with the five
// pages. The map and the trip planner fill the space between; other pages scroll in <main>.
export default function Layout() {
  const { dark, toggle } = useTheme();
  const { lang, setLang } = useLang();
  const t = useT();
  const { pathname } = useLocation();
  const [chatOpen, setChatOpen] = useState(false);
  useEffect(() => {
    document.title = TITLES[pathname] ?? TITLES["/"];
    document.querySelector("main")?.scrollTo(0, 0);
  }, [pathname]);
  const link = (bottom: boolean) => ({ isActive }: { isActive: boolean }) =>
    bottom
      ? `flex h-full flex-col items-center justify-center gap-0.5 text-[11px] font-medium ${
          isActive ? "text-blue-800 dark:text-blue-300" : "text-neutral-600 dark:text-neutral-400"
        }`
      : `flex min-h-9 items-center rounded-lg px-3 text-sm font-medium ${
          isActive
            ? "bg-blue-50 text-blue-800 dark:bg-blue-950 dark:text-blue-200"
            : "text-neutral-600 hover:bg-neutral-100 hover:text-neutral-900 dark:text-neutral-300 dark:hover:bg-neutral-800 dark:hover:text-white"
        }`;
  return (
    <div className="flex h-dvh flex-col bg-neutral-50 text-neutral-900 dark:bg-neutral-950 dark:text-neutral-100">
      <header className="z-40 shrink-0 border-b border-neutral-200 bg-white pt-[env(safe-area-inset-top)] dark:border-neutral-800 dark:bg-neutral-900">
        <nav aria-label="Main" className="mx-auto flex h-12 max-w-6xl items-center gap-1 pl-[max(0.75rem,env(safe-area-inset-left))] pr-[max(0.5rem,env(safe-area-inset-right))]">
          <NavLink to="/" end className="mr-2 flex min-h-9 shrink-0 items-center gap-2 font-semibold" aria-label={t("nav.homeLink")}>
            <img src="/icons/icon.svg" alt="" className="size-6" />
            <span className="text-sm">{t("nav.appName")}</span>
          </NavLink>
          {/* Wider screens: the pages in the top bar. Phones: in the bottom bar. */}
          <ul className="hidden min-w-0 flex-1 items-center justify-end gap-0.5 md:flex">
            {PAGES.map((p) => (
              <li key={p.to} className="shrink-0">
                <NavLink to={p.to} end={p.end} className={link(false)}>{t(p.label)}</NavLink>
              </li>
            ))}
          </ul>
          <span className="flex-1 md:hidden" />
          <button
            type="button"
            onClick={() => setChatOpen((o) => !o)}
            aria-expanded={chatOpen}
            aria-label={t("chat.open")}
            title={t("chat.open")}
            className="ml-1 flex h-9 shrink-0 items-center gap-1.5 rounded-lg px-2 text-sm font-semibold text-blue-800 hover:bg-neutral-100 dark:text-blue-300 dark:hover:bg-neutral-800"
          >
            <ChatIcon />
            <span className="hidden lg:inline">{t("chat.open")}</span>
          </button>
          <button
            type="button"
            onClick={() => setLang(lang === "en" ? "te" : "en")}
            lang={lang === "en" ? "te" : "en"}
            aria-label={t("nav.lang.label")}
            title={t("nav.lang.label")}
            className="ml-1 flex h-9 min-w-9 shrink-0 items-center justify-center rounded-lg px-1.5 text-sm font-semibold text-blue-800 hover:bg-neutral-100 dark:text-blue-300 dark:hover:bg-neutral-800"
          >
            {t("nav.lang.button")}
          </button>
          <button
            type="button"
            onClick={toggle}
            className="flex size-9 shrink-0 items-center justify-center rounded-lg text-neutral-600 hover:bg-neutral-100 dark:text-neutral-300 dark:hover:bg-neutral-800"
            aria-label={dark ? t("nav.themeLight") : t("nav.themeDark")}
            title={dark ? t("nav.themeLight") : t("nav.themeDark")}
          >
            <SunMoon dark={dark} />
          </button>
        </nav>
        <StatusBanner />
      </header>
      {/* Keyed by language: switching redraws the page with the new texts and dates. */}
      <main key={lang} className={`min-h-0 flex-1 ${FULL_HEIGHT.has(pathname) ? "overflow-hidden" : "overflow-y-auto"}`}>
        <Outlet />
        {/* Pages that scroll end with the footer (the map pages fill the screen). */}
        {!FULL_HEIGHT.has(pathname) && (
          <footer className="mx-auto flex max-w-6xl flex-wrap gap-x-3 gap-y-1 border-t border-neutral-200 px-4 py-4 text-xs text-neutral-600 dark:border-neutral-800 dark:text-neutral-400">
            <Link to="/explore/privacy" className="font-semibold text-blue-800 hover:underline dark:text-blue-300">{t("footer.privacy")}</Link>
            <span>{t("footer.note")}</span>
          </footer>
        )}
      </main>
      <AskAir open={chatOpen} onClose={() => setChatOpen(false)} />
      <nav aria-label={t("nav.bottom")} className="z-40 shrink-0 border-t border-neutral-200 bg-white pb-[env(safe-area-inset-bottom)] md:hidden dark:border-neutral-800 dark:bg-neutral-900">
        <ul className="grid h-14 grid-cols-5">
          {PAGES.map((p) => (
            <li key={p.to}>
              <NavLink to={p.to} end={p.end} className={link(true)}>
                <svg viewBox="0 0 24 24" className="size-6" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" strokeLinecap="round" aria-hidden="true">
                  {p.icon}
                </svg>
                <span className="max-w-full truncate px-0.5">{t(p.label)}</span>
              </NavLink>
            </li>
          ))}
        </ul>
      </nav>
    </div>
  );
}
