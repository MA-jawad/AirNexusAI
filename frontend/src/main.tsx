import { lazy, StrictMode, Suspense } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Outlet, Route, Routes, useLocation } from "react-router-dom";
import { LangProvider } from "./i18n";
import Layout from "./Layout";
import AboutPage from "./pages/AboutPage";
import PrivacyPage from "./pages/PrivacyPage";
import NewsPage from "./pages/NewsPage";
import ExploreHub, { BackToExplore } from "./pages/ExploreHub";
import ExplorePage from "./pages/ExplorePage";
import IndustriesInfoPage from "./pages/IndustriesInfoPage";
import ForecastPage from "./pages/ForecastPage";
import HomePage from "./pages/HomePage";
import MapPage from "./pages/MapPage";

// Loaded on first visit: its 3D and animation code is not needed elsewhere.
const VisualizationPage = lazy(() => import("./pages/VisualizationPage"));
import "./index.css";

/** An old address: the same page at its new place, with the query and fragment kept. */
function Moved({ to }: { to: string }) {
  const { search, hash } = useLocation();
  return <Navigate to={`${to}${search}${hash}`} replace />;
}

/** Explore pages get a "← Explore" link on top (not the hub, not the full-screen 3D view). */
function ExploreShell() {
  const { pathname } = useLocation();
  const plain = pathname.replace(/\/$/, "") === "/explore" || pathname.startsWith("/explore/visualization");
  return (
    <>
      {!plain && <BackToExplore />}
      <Outlet />
    </>
  );
}

const visualization = (
  <Suspense fallback={<p className="p-6 text-sm">Loading the visualization…</p>}>
    <VisualizationPage />
  </Suspense>
);

// Pages (docs/ux_v2.md): Home, Map, Plan trip, News, and Explore with the expert pages.
// Addresses from before 17 Oct 2026 (/forecast, /visualization, /about) move to Explore.
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <LangProvider>
    <BrowserRouter>
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<HomePage />} />
          <Route path="map" element={<MapPage key="map" />} />
          <Route path="trip" element={<MapPage key="trip" tripPage />} />
          <Route path="news" element={<NewsPage />} />
          <Route path="explore" element={<ExploreShell />}>
            <Route index element={<ExploreHub />} />
            <Route path="forecast" element={<ForecastPage />} />
            <Route path="visualization" element={visualization} />
            <Route path="data" element={<ExplorePage />} />
            <Route path="industries" element={<IndustriesInfoPage />} />
            <Route path="about" element={<AboutPage />} />
            <Route path="privacy" element={<PrivacyPage />} />
          </Route>
          <Route path="forecast" element={<Moved to="/explore/forecast" />} />
          <Route path="visualization" element={<Moved to="/explore/visualization" />} />
          <Route path="about" element={<Moved to="/explore/about" />} />
          <Route path="*" element={<HomePage />} />
        </Route>
      </Routes>
    </BrowserRouter>
    </LangProvider>
  </StrictMode>,
);

// Installable app + offline copy (public/sw.js). Only in the build: in `npm run dev` a
// service worker would get in the way of live reloading.
if (import.meta.env.PROD && "serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch((e) => console.warn("service worker:", e));
  });
}
