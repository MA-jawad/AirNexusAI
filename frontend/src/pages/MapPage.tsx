import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api/client";
import { CamsMapNote, stationDataOld } from "../components/CamsNote";
import ErrorBoundary from "../components/ErrorBoundary";
import LayersPanel from "../components/LayersPanel";
import RoutePlanner from "../components/RoutePlanner";
import Legend from "../components/Legend";
import MapView, { CITY_ZOOM, type MapTap } from "../components/MapView";
import IndustryPanel from "../components/IndustryPanel";
import StationPanel from "../components/StationPanel";
import TimeBar from "../components/TimeBar";
import ViewToggle, { viewFromUrl, type View } from "../components/ViewToggle";
import type { BestTimes, SatelliteProduct, TripRequest } from "../api/types";
import type { SearchBias } from "../components/PlaceInput";
import { useApi } from "../hooks/useApi";
import { tr } from "../i18n";
import { isPhone, isShort } from "../lib/basemap";
import { isSet, MAX_STOPS, newKey, tripFromUrl, withStations, writeTripToUrl, type TripPlace, type TripState } from "../lib/trip";
import { surfaceOf } from "../lib/heatmap";
import { istDate, sameHour } from "../lib/time";

const WINDOW_DAYS = 7;

// Expert layers a link can switch on (?layers=industries,satellite; Explore → Industries &
// satellite uses it): they start on, with "More layers" open.
const LAYER_NAMES = ["industries", "wind", "fires", "satellite", "street"] as const;
type LayerName = (typeof LAYER_NAMES)[number];
function layersFromUrl(): Set<LayerName> {
  const v = new URLSearchParams(window.location.search).get("layers") ?? "";
  return new Set(v.split(",").filter((x): x is LayerName => (LAYER_NAMES as readonly string[]).includes(x)));
}

// The selected station lives in the URL (?station=5628), so a link opens it directly.
function stationFromUrl(): number | null {
  const id = Number(new URLSearchParams(window.location.search).get("station"));
  return Number.isInteger(id) && id > 0 ? id : null;
}

/** Keeps `px` up to date with a distance measured from an element (header, time bar, the
 *  route planner's sheet). A callback ref, so elements that appear later are measured too. */
function useMeasured<T extends HTMLElement>(measure: (el: T) => number) {
  const [el, setEl] = useState<T | null>(null);
  const [px, setPx] = useState(0);
  useLayoutEffect(() => {
    if (!el) {
      setPx(0);
      return;
    }
    const update = () => setPx(measure(el));
    update();
    const observer = new ResizeObserver(update);
    observer.observe(el);
    window.addEventListener("resize", update);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", update);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [el]);
  return [setEl, px] as const;
}

/** The map; on /trip (`tripPage`) with the route planner open (docs/ux_v2.md). */
export default function MapPage({ tripPage = false }: { tripPage?: boolean }) {
  const navigate = useNavigate();
  const [startLayers] = useState(layersFromUrl);
  // Home's "Walk / cycle to school" opens the planner with the school preset (?school=1).
  const [schoolStart] = useState(() => new URLSearchParams(window.location.search).get("school") === "1");
  const stations = useApi(() => api.stations(), []);
  const phone = useMemo(isPhone, []);
  const reference = stations.data?.reference_utc ?? null;
  const firstDay = useMemo(() => {
    const firsts = (stations.data?.stations ?? []).map((s) => s.first_hour_utc).filter((t): t is string => t != null);
    return firsts.length ? istDate(firsts.reduce((a, b) => (Date.parse(a) < Date.parse(b) ? a : b))) : "2018-04-16";
  }, [stations.data]);

  // Selected station (kept in the URL).
  const [selectedId, setSelectedId] = useState<number | null>(stationFromUrl);
  const close = useCallback(() => setSelectedId(null), []);

  // Route planner (closed at start); its whole state is in the URL, so a link restores a trip.
  const [trip, setTrip] = useState<TripState>(() => {
    const s = tripFromUrl();
    return tripPage ? { ...s, open: true } : s;
  });
  // Old links name stations by id: fill in their places once the stations are known.
  useEffect(() => {
    if (stations.data) setTrip((s) => withStations(s, stations.data!.stations));
  }, [stations.data]);
  // Current AQI or the station forecast 6/12/24 h ahead (?view=12 in the URL).
  const [view, setView] = useState<View>(viewFromUrl);
  useEffect(() => {
    const url = new URL(window.location.href);
    if (selectedId == null) url.searchParams.delete("station");
    else url.searchParams.set("station", String(selectedId));
    writeTripToUrl(url, trip);
    url.searchParams.delete("school"); // used once, at the start
    url.searchParams.delete("layers");
    if (view === "current") url.searchParams.delete("view");
    else url.searchParams.set("view", String(view));
    window.history.replaceState(window.history.state, "", url); // keep the router's state
  }, [selectedId, trip, view]);
  const selected = stations.data?.stations.find((s) => s.id === selectedId);
  // On phones the station panel and the route planner share the bottom: one at a time.
  useEffect(() => {
    if (phone && selectedId != null) setTrip((r) => (r.open ? { ...r, open: false } : r));
  }, [phone, selectedId]);
  const openRoutes = () => {
    setSelectedId(null); // map taps now set the trip's places
    setTime(null); // routes use the newest PM2.5 and the forecast, not the time bar
    setTrip((r) => ({ ...r, open: true }));
  };
  // The slider asks again only after it rests for a moment.
  const [lambda, setLambda] = useState(trip.lambda);
  useEffect(() => {
    const t = window.setTimeout(() => setLambda(trip.lambda), 250);
    return () => window.clearTimeout(t);
  }, [trip.lambda]);

  // Time: null = latest data. The frames hold every station's AQI for each hour of a
  // 7-day window, so the slider and play need no further requests within the window.
  const [time, setTime] = useState<string | null>(null);
  const [windowEnd, setWindowEnd] = useState<string | null>(null);
  const frames = useApi(() => api.frames({ end: windowEnd ?? undefined, days: WINDOW_DAYS }), [windowEnd]);
  const frameAqi = useMemo(() => {
    const f = frames.data;
    if (time == null || !f) return null;
    const j = f.times_utc.findIndex((t) => sameHour(t, time));
    if (j < 0) return null;
    return new Map(f.station_ids.map((id, i) => [id, f.aqi[i][j]]));
  }, [time, frames.data]);

  // Forecasts start at the newest data, so the forecast view goes back to the latest hour.
  const forecast = useApi(() => (view === "current" ? Promise.resolve(undefined) : api.forecast(view)), [view]);
  const changeView = (v: View) => {
    if (v !== "current") setTime(null);
    setView(v);
  };

  // Estimated PM2.5 between stations as a smooth surface (kriged daily estimate), on by
  // default in the current view: the day of the chosen hour (latest view: the newest day
  // with an estimate). One request per day; the previous day stays until the next arrives.
  const [heatmapOn, setHeatmapOn] = useState(true);
  const gridWanted = time != null ? istDate(time) : null;
  const heatmapWanted = heatmapOn && view === "current";
  const heatmap = useApi(
    () => (heatmapWanted ? api.heatmap(gridWanted ?? undefined) : Promise.resolve(undefined)),
    [heatmapWanted, gridWanted],
  );
  const heatmapData = heatmap.error ? null : (heatmap.data ?? null);
  const surface = useMemo(() => (heatmapData ? surfaceOf(heatmapData) : null), [heatmapData]);

  // Wind vectors (off by default): the hour on the time bar (latest: the newest data hour),
  // or the forecast hour in the forecast view.
  const [windOn, setWindOn] = useState(startLayers.has("wind"));
  const windQuery = view === "current" ? { time: time ?? reference ?? undefined } : { horizon: view };
  const windKey = JSON.stringify(windQuery);
  const wind = useApi(() => (windOn ? api.wind(windQuery) : Promise.resolve(undefined)), [windOn, windKey]);
  const windData = windOn && !wind.error ? (wind.data ?? null) : null;

  // Fires (NASA FIRMS) and satellite columns (Earth Engine), off by default: the IST day of
  // the time bar (latest: the newest data's day), or of the forecast hour.
  const [firesOn, setFiresOn] = useState(startLayers.has("fires"));
  const [satOn, setSatOn] = useState(startLayers.has("satellite"));
  const [satProduct, setSatProduct] = useState<SatelliteProduct>("no2");
  const layerDay =
    view === "current"
      ? (gridWanted ?? (reference ? istDate(reference) : undefined))
      : forecast.data
        ? istDate(forecast.data.valid_utc)
        : undefined;
  const fires = useApi(() => (firesOn ? api.fires(layerDay) : Promise.resolve(undefined)), [firesOn, layerDay]);
  const sat = useApi(
    () => (satOn ? api.satellite(satProduct, layerDay) : Promise.resolve(undefined)),
    [satOn, satProduct, layerDay],
  );
  // Industrial sites by type and tier (docs/industries.md); a tap opens a site's card.
  const [industriesOn, setIndustriesOn] = useState(startLayers.has("industries"));
  const [renewablesOn, setRenewablesOn] = useState(false);
  const [industryId, setIndustryId] = useState<string | null>(null);
  const industryDay = gridWanted ?? undefined;
  const industries = useApi(
    () => (industriesOn ? api.industries(industryDay) : Promise.resolve(undefined)),
    [industriesOn, industryDay],
  );
  const industrySite =
    view === "current" && industriesOn ? industries.data?.sites.find((x) => x.osm_id === industryId) : undefined;
  const closeIndustry = useCallback(() => setIndustryId(null), []);


  // Station feed older than 3 h: the CAMS model at the stations, clearly labelled (latest view only).
  const status = useApi(() => api.status(), []);
  const feedOld = stationDataOld(status.data?.latest_data_utc);
  const cams = useApi(() => (feedOld ? api.cams() : Promise.resolve(undefined)), [feedOld]);
  const camsShown = feedOld && view === "current" && time == null && !cams.error ? (cams.data ?? null) : null;

  // ------------------------------------------------------------ route planner
  // Plan as soon as the start and the destination are set (stops still empty are left out).
  const places = trip.places;
  const ready = trip.open && isSet(places[0]) && isSet(places[places.length - 1]);
  const request: TripRequest | null = ready
    ? {
        // Coordinates only: a name arriving later (reverse search) must not plan again.
        points: places.filter(isSet).map((p) => ({ lat: p.lat!, lon: p.lon! })),
        mode: trip.mode,
        lambda,
        ...(trip.depart ? { depart: trip.depart } : {}),
      }
    : null;
  const requestKey = request ? JSON.stringify(request) : null;
  const plan = useApi(() => (request ? api.planTrip(request) : Promise.resolve(undefined)), [requestKey]);
  const planData = ready && !plan.error ? plan.data : undefined;

  // Best time to leave: checked once the routes are shown; kept when only the departure
  // changes (a tap on a best time plans for that time), forgotten when the trip changes.
  const [best, setBest] = useState<BestTimes | undefined>(undefined);
  const [bestState, setBestState] = useState<"idle" | "loading" | "error">("idle");
  const bestKey = request ? JSON.stringify({ ...request, depart: undefined }) : null;
  const bestRequest = useRef(request);
  bestRequest.current = request;
  const findBest = useCallback(() => {
    const r = bestRequest.current;
    if (!r) return;
    setBestState("loading");
    api
      .bestTime({ ...r, depart: undefined })
      .then((b) => {
        if (bestRequest.current && JSON.stringify({ ...bestRequest.current, depart: undefined }) !== JSON.stringify({ ...r, depart: undefined })) return;
        setBest(b);
        setBestState("idle");
      })
      .catch(() => setBestState("error"));
  }, []);
  const planShown = planData != null;
  useEffect(() => {
    setBest(undefined);
    setBestState("idle");
    if (bestKey && planShown) findBest();
  }, [bestKey, planShown, findBest]);

  // A place set from a map tap, a dragged pin or GPS first shows its coordinates (or the
  // station's name); the address search then names it, if it is still at that spot.
  const relabel = useCallback((key: string, lat: number, lon: number, prefix = "") => {
    api
      .placeAt(lat, lon)
      .then((found) => {
        if (!found) return;
        const label = `${prefix}${found.name}`;
        setTrip((s) => ({
          ...s,
          places: s.places.map((p) => (p.key === key && p.lat === lat && p.lon === lon ? { ...p, label } : p)),
        }));
      })
      .catch(() => {});
  }, []);
  const pointPlace = (key: string, tap: MapTap): TripPlace => ({
    key,
    lat: tap.lat,
    lon: tap.lon,
    label: tap.label ?? `${tap.lat.toFixed(4)}, ${tap.lon.toFixed(4)}`,
    stationId: tap.stationId,
  });

  // A map tap: the 1st sets A (start), the 2nd B (destination), more add stops before B (up
  // to MAX_STOPS). An empty start or destination (cleared, or its pin tapped) is filled first.
  const addTap = (tap: MapTap) => {
    const last = places.length - 1;
    let index = !isSet(places[0]) ? 0 : !isSet(places[last]) ? last : places.findIndex((p, i) => i > 0 && i < last && !isSet(p));
    const insert = index < 0;
    if (insert && last - 1 >= MAX_STOPS) return;
    if (insert) index = last;
    const key = insert ? newKey() : places[index].key;
    const place = pointPlace(key, tap);
    setTrip((s) => {
      const list = [...s.places];
      if (insert) list.splice(list.length - 1, 0, place);
      else list[index] = place;
      return { ...s, places: list };
    });
    if (tap.stationId == null) relabel(key, tap.lat, tap.lon);
  };
  // A tap on a pin removes it: a stop goes, the start or destination becomes empty again.
  const removePlace = (i: number) =>
    setTrip((s) => {
      const last = s.places.length - 1;
      if (i > 0 && i < last) return { ...s, places: s.places.filter((_, k) => k !== i) };
      return { ...s, places: s.places.map((p, k) => (k === i ? { key: p.key, lat: null, lon: null, label: "" } : p)) };
    });
  const movePlace = (i: number, lat: number, lon: number) => {
    const key = places[i].key;
    setTrip((s) => ({
      ...s,
      places: s.places.map((p, k) => (k === i ? pointPlace(p.key, { lat, lon }) : p)),
    }));
    relabel(key, lat, lon);
  };

  // "Use my location": the browser's GPS (needs HTTPS, or localhost on this PC).
  const [locating, setLocating] = useState(false);
  const [locateError, setLocateError] = useState<string | null>(null);
  const locateMe = () => {
    if (!window.isSecureContext || !navigator.geolocation) {
      setLocateError(tr("routes.locate.https"));
      return;
    }
    setLocating(true);
    setLocateError(null);
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setLocating(false);
        const { latitude: lat, longitude: lon } = pos.coords;
        const key = places[0].key;
        setTrip((s) => ({ ...s, places: s.places.map((p, i) => (i === 0 ? { key, lat, lon, label: tr("routes.myLocationName") } : p)) }));
        relabel(key, lat, lon, `${tr("routes.myLocationName")}: `);
      },
      (err) => {
        setLocating(false);
        setLocateError(err.code === err.PERMISSION_DENIED ? tr("routes.locate.refused") : tr("routes.locate.failed"));
      },
      { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 },
    );
  };

  // The address search prefers places near the part of the map on screen.
  // Zoomed out (whole state): no bias, so the API's AP default applies.
  const [mapView, setMapView] = useState<SearchBias | null>(null);
  // Street-scale city surfaces (Vijayawada): an expert layer ("More layers"), drawn when
  // zoomed in on a city with the state surface on.
  const [streetOn, setStreetOn] = useState(startLayers.has("street"));
  const cityWanted = streetOn && heatmapWanted && mapView != null && mapView.zoom >= CITY_ZOOM - 1;
  const citySurface = useApi(
    () => (cityWanted ? api.citySurface(heatmapData?.date) : Promise.resolve(undefined)),
    [cityWanted, heatmapData?.date],
  );
  const cityData = cityWanted && !citySurface.error ? (citySurface.data ?? null) : null;
  const cityShown =
    cityData != null && mapView != null && mapView.zoom >= CITY_ZOOM &&
    cityData.cities.some((c) =>
      mapView.lat >= c.lat0 && mapView.lat <= c.lat0 + c.ny * c.step && mapView.lon >= c.lon0 && mapView.lon <= c.lon0 + c.nx * c.step);
  // Walk/cycle: the quiet-street route on the map (until the routes change).
  const [quietShown, setQuietShown] = useState(false);
  useEffect(() => setQuietShown(false), [planData]);
  const biasKey = mapView && mapView.zoom >= 8
    ? `${(Math.round(mapView.lat * 10) / 10).toFixed(1)},${(Math.round(mapView.lon * 10) / 10).toFixed(1)},${Math.round(mapView.zoom)}`
    : null;
  const bias = useMemo<SearchBias | null>(() => {
    if (!biasKey) return null;
    const [lat, lon, zoom] = biasKey.split(",").map(Number);
    return { lat, lon, zoom };
  }, [biasKey]);
  const [sheetRef, sheetHeight] = useMeasured<HTMLElement>((el) => el.offsetHeight);

  // Screen space taken by the header (top) and the time bar (bottom).
  // Measured inside the map's box (the navigation bar sits above it).
  const [headerRef, headerBottom] = useMeasured<HTMLDivElement>((el) => el.offsetTop + el.offsetHeight);
  const [barRef, barTop] = useMeasured<HTMLDivElement>(
    (el) => (el.offsetParent ? (el.offsetParent as HTMLElement).clientHeight - el.offsetTop : 0), // 0 while hidden
  );
  const bottomInset = phone ? barTop : 0;

  // Phones and low screens with a station open: only the title stays on top, the panel
  // needs the room.
  const short = useMemo(isShort, []);
  const compactHeader = (phone || short) && (selected != null || industrySite != null || trip.open);

  return (
    <div
      className="relative h-full w-full overflow-hidden bg-neutral-100 text-neutral-900"
      style={{ "--bottom-inset": `${barTop}px` } as CSSProperties}
    >
      <MapView
        stations={stations.data?.stations ?? []}
        forecast={view !== "current" ? (forecast.data ?? null) : null}
        industries={view === "current" && industriesOn ? (industries.data ?? null) : null}
        renewables={renewablesOn}
        industryId={industryId}
        onIndustry={(s) => setIndustryId(s?.osm_id ?? null)}
        wind={windData}
        fires={firesOn && !fires.error ? (fires.data ?? null) : null}
        satellite={satOn && !sat.error ? (sat.data ?? null) : null}
        surface={heatmapWanted ? surface : null}
        trip={planData ?? null}
        tripPick={trip.pick}
        onTripPick={(pick) => setTrip((s) => ({ ...s, pick }))}
        tripPlaces={trip.open ? places : null}
        onPlaceMove={movePlace}
        onPlaceRemove={removePlace}
        onMapTap={trip.open ? addTap : null}
        onView={setMapView}
        citySurface={cityData}
        tripQuiet={quietShown}
        cams={camsShown}
        time={time}
        frameAqi={frameAqi}
        topInset={headerBottom}
        bottomInset={phone && trip.open ? sheetHeight : bottomInset}
        selectedId={selectedId}
        onSelect={setSelectedId}
      />
      <div
        ref={headerRef}
        className="pointer-events-none absolute z-10 left-[max(0.75rem,env(safe-area-inset-left))] right-[max(0.75rem,env(safe-area-inset-right))] top-3 flex flex-col gap-2 sm:right-auto sm:w-96"
      >
        <div className="flex items-center gap-2 self-start">
          <h1 className="sr-only">{tr("map.h1")}</h1>
          {!trip.open && (
            <button
              type="button"
              onClick={openRoutes}
              className="pointer-events-auto min-h-9 rounded-xl bg-white/95 px-3 text-sm font-semibold text-blue-800 shadow"
            >
              {tr("map.routes")}
            </button>
          )}
        </div>
        {!compactHeader && (
          <ViewToggle view={view} onView={changeView} forecast={forecast.data} loading={forecast.loading} error={forecast.error} />
        )}
        {!compactHeader && <Legend mode={view === "current" ? "aqi" : "pm25"} />}
        {!compactHeader && camsShown && <CamsMapNote cams={camsShown} />}
        {!compactHeader && (
          <LayersPanel
            moreOpen={startLayers.size > 0}
            street={streetOn}
            onStreet={() => setStreetOn((on) => !on)}
            forecastView={view !== "current"}
            wind={windOn}
            onWind={() => setWindOn((on) => !on)}
            windData={windData}
            windError={windOn ? wind.error : undefined}
            fires={firesOn}
            onFires={() => setFiresOn((on) => !on)}
            firesData={fires.error ? null : (fires.data ?? null)}
            firesError={firesOn ? fires.error : undefined}
            satellite={satOn}
            onSatellite={() => setSatOn((on) => !on)}
            satProduct={satProduct}
            onSatProduct={setSatProduct}
            satData={sat.error ? null : (sat.data ?? null)}
            satError={satOn ? sat.error : undefined}
            layerDay={layerDay ?? null}
            heatmap={heatmapOn}
            onHeatmap={() => setHeatmapOn((on) => !on)}
            loading={heatmap.loading}
            error={heatmap.error}
            data={heatmapData}
            wanted={gridWanted}
            industries={industriesOn}
            onIndustries={() => {
              setIndustriesOn((on) => !on);
              setIndustryId(null);
            }}
            renewables={renewablesOn}
            cityShown={cityShown}
            onRenewables={() => setRenewablesOn((on) => !on)}
          />
        )}
      </div>
      {selected && (
        <ErrorBoundary
          key={selected.id}
          fallback={(reset) => (
            <div role="alert" className="absolute inset-x-3 bottom-40 z-30 rounded-xl bg-white p-3 text-sm shadow-lg sm:bottom-auto sm:left-3 sm:right-auto sm:top-56 sm:w-96">
              Could not show this station.{" "}
              <button type="button" className="font-semibold text-blue-700" onClick={() => { reset(); close(); }}>
                Close
              </button>
            </div>
          )}
        >
          <StationPanel
            station={selected}
            onClose={close}
            time={time}
            seriesEnd={time != null ? (windowEnd ?? reference ?? undefined) : undefined}
            top={phone ? undefined : headerBottom + 8}
            bottom={phone ? barTop : undefined}
          />
        </ErrorBoundary>
      )}
      {industrySite && !selected && (
        <IndustryPanel
          key={industrySite.osm_id}
          site={industrySite}
          cluster={industries.data?.clusters.find((c) => c.cluster_id === industrySite.cluster_id) ?? null}
          station={stations.data?.stations.find((s) => s.id === industrySite.nearest_station_id)}
          day={industries.data?.date ?? null}
          onClose={closeIndustry}
          onStation={(id) => {
            setIndustryId(null);
            setSelectedId(id);
          }}
          top={phone ? undefined : headerBottom + 8}
          bottom={phone ? barTop : undefined}
        />
      )}
      {trip.open && (
        <RoutePlanner
          quietShown={quietShown}
          onQuiet={setQuietShown}
          trip={trip}
          setTrip={setTrip}
          stations={stations.data?.stations ?? []}
          bias={bias}
          plan={planData}
          loading={plan.loading}
          error={ready ? (plan.error as Error | undefined) : undefined}
          best={best}
          bestState={bestState}
          onFindBest={findBest}
          locating={locating}
          locateError={locateError}
          onUseLocation={locateMe}
          schoolStart={schoolStart}
          onClose={() => {
            setTrip((r) => ({ ...r, open: false }));
            if (tripPage) navigate("/map");
          }}
          phone={phone}
          short={short}
          sheetRef={sheetRef}
        />
      )}
      <TimeBar
        hidden={trip.open}
        ref={barRef}
        frames={frames.data}
        loading={frames.loading}
        time={time}
        reference={reference}
        firstDay={firstDay}
        onTime={(t) => {
          setTime(t);
          if (t != null) setView("current"); // the forecast does not follow the time bar
        }}
        onWindow={setWindowEnd}
      />
    </div>
  );
}
