import { Link } from "react-router-dom";
import Info from "../components/Info";
import { currentLang, tr } from "../i18n";

function Section({ title, children, exempt = false }: { title: string; children: React.ReactNode; exempt?: boolean }) {
  return (
    <section data-exempt-text={exempt ? "" : undefined} className="rounded-2xl border border-neutral-200 bg-white p-4 sm:p-5 dark:border-neutral-800 dark:bg-neutral-900">
      <h2 className="text-lg font-semibold">{title}</h2>
      <div className="mt-3 space-y-3 text-sm leading-relaxed text-neutral-700 dark:text-neutral-300">{children}</div>
    </section>
  );
}

const A = "font-medium text-blue-700 underline-offset-2 hover:underline dark:text-blue-300";

const SOURCES: { name: string; url: string; use: string; status: "used" | "planned" }[] = [
  { name: "CPCB / APPCB stations via OpenAQ", url: "https://openaq.org", use: "Hourly pollutant concentrations of the Andhra Pradesh stations, live and history", status: "used" },
  { name: "CPCB Central Control Room portal", url: "https://airquality.cpcb.gov.in/ccr/", use: "Older station history (downloaded by hand, as the portal asks)", status: "used" },
  { name: "Open-Meteo", url: "https://open-meteo.com", use: "Weather history (ERA5 reanalysis) and weather forecasts: wind, temperature, humidity, rain, boundary layer", status: "used" },
  { name: "CAMS (Copernicus Atmosphere Monitoring Service) via Open-Meteo", url: "https://atmosphere.copernicus.eu", use: "Model PM2.5/PM10 forecasts: the labelled model estimate shown while the station feed is paused (never used as a measurement)", status: "used" },
  { name: "OpenStreetMap", url: "https://www.openstreetmap.org", use: "Roads for routing (GraphHopper), land use, coastline, places, industrial sites", status: "used" },
  { name: "WRI Global Power Plant Database v1.3.0 (CC BY 4.0)", url: "https://datasets.wri.org/dataset/globalpowerplantdatabase", use: "Power plant capacity, fuel and commissioning year for the industries layer", status: "used" },
  { name: "Terrain Tiles (AWS Open Data)", url: "https://registry.opendata.aws/terrain-tiles/", use: "Elevation of stations and map cells", status: "used" },
  { name: "OpenFreeMap / OpenMapTiles", url: "https://openfreemap.org", use: "Base map", status: "used" },
  { name: "NASA FIRMS", url: "https://firms.modaps.eosdis.nasa.gov", use: "Active fires and heat sources seen by VIIRS (NOAA-20, NOAA-21, Suomi NPP): the map's fire layer", status: "used" },
  { name: "Google Earth Engine: Sentinel-5P, MODIS/VIIRS", url: "https://earthengine.google.com", use: "Satellite NO₂, SO₂, CO and aerosol optical depth on the map's satellite layer", status: "used" },
];

// The public source code (MIT licence). Empty: the Code section names the licence only.
const REPO_URL = "https://github.com/MA-jawad/AirNexusAI";

export default function AboutPage() {
  return (
    <div className="mx-auto max-w-4xl space-y-6 px-4 py-8">
      <header>
        <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">{tr("about.title")}</h1>
        {currentLang() === "te" && <p className="mt-1 text-xs text-neutral-500">{tr("page.englishOnly")}</p>}
        <p className="mt-2 text-neutral-700 dark:text-neutral-300">
          A free air-pollution map, forecast and healthy-route planner for Andhra Pradesh.
        </p>
      </header>

      <Section title="Goals">
        <ul className="list-disc space-y-1 pl-5">
          <li><strong>See the air across the whole state, not only at the ~20 stations:</strong> <Info label="See the air across the whole state, not only at the ~20 stations">estimate PM2.5 between stations from the stations' daily values.</Info></li>
          <li><strong>Over time:</strong> <Info label="Over time">the past hours and days, now, and the next 6–48 hours.</Info></li>
          <li><strong>Healthier trips:</strong> <Info label="Healthier trips">road routes that trade a little travel time for cleaner air, and the best time to leave.</Info></li>
          <li><strong>Easy to ask:</strong> <Info label="Easy to ask">a chat assistant on the website and on Telegram that answers from our own data.</Info></li>
        </ul>
      </Section>

      <Section title="Team">
        <ul className="space-y-1">
          <li><strong>M. A. Jawad Ali Khan</strong> and <strong>Tushar Venket Challa</strong>: SIC AI-course project</li>
          <li>Part of our final-year project at IIITDM Kurnool under the guidance of <strong>Prof. Sathya Babu Korra</strong>.</li>
        </ul>
      </Section>

      <Section title="How it works">
        <ul className="list-disc space-y-1 pl-5">
          <li><strong>Every hour:</strong> <Info label="Every hour">new station readings are fetched, checked and stored; the map, forecasts and news are then refreshed.</Info></li>
          <li><strong>AQI:</strong> <Info label="AQI">computed from the pollutant concentrations with CPCB's National AQI breakpoints (24-hour averages; 8-hour for CO and O₃).</Info></li>
          <li><strong>Cleaning:</strong> <Info label="Cleaning">every hourly value is checked (impossible values, stuck instruments, spikes, known faulty periods); see the <Link to="/explore/data" className={A}>Data Explorer</Link>.</Info></li>
          <li><strong>Between stations:</strong> <Info label="Between stations">daily PM2.5 on 6 km hexagons from distance-weighted station values, drawn as a smooth surface. It is an estimate, least certain far from stations.</Info></li>
          <li><strong>Forecast:</strong> <Info label="Forecast">an XGBoost model per forecast hour (6, 12, 24 h) uses the past day of PM2.5 and weather at each station. See the <Link to="/explore/forecast" className={A}>Forecast</Link> page.</Info></li>
          <li><strong>Routes:</strong> <Info label="Routes">GraphHopper on OpenStreetMap roads; each route is scored by the PM2.5 you would breathe on the way, for your travel mode.</Info></li>
          <li><strong>Ask AP Air:</strong> <Info label="Ask AP Air">an open language model on our own server calls our data tools; numbers in its answers are checked against the tool results.</Info></li>
        </ul>
      </Section>

      <Section title="Data sources">
        <ul className="space-y-2">
          {SOURCES.map((s) => (
            <li key={s.name} className="flex flex-wrap items-baseline gap-x-2">
              <a href={s.url} className={A} target="_blank" rel="noreferrer">{s.name}</a>
              <span className={`rounded px-1.5 py-0.5 text-[11px] font-semibold ${s.status === "used" ? "bg-green-100 text-green-900 dark:bg-green-950 dark:text-green-200" : "bg-neutral-100 text-neutral-700 dark:bg-neutral-800 dark:text-neutral-300"}`}>
                {s.status === "used" ? "in use" : "planned"}
              </span>
              <Info label={s.name}>{s.use}</Info>
            </li>
          ))}
        </ul>
        <p>No paid air-quality data is used: only government and free sources.</p>
      </Section>

      <Section title="Attribution" exempt>
        <ul className="list-disc space-y-1 pl-5">
          <li>Air quality data: Central Pollution Control Board (CPCB) and Andhra Pradesh Pollution Control Board (APPCB), via <a href="https://openaq.org" className={A} target="_blank" rel="noreferrer">OpenAQ</a>. Live readings are unvalidated.</li>
          <li><a href="https://open-meteo.com/" className={A} target="_blank" rel="noreferrer">Weather data by Open-Meteo.com</a> (CC BY 4.0); ERA5 contains modified Copernicus Climate Change Service information.</li>
          <li>Air-quality model: CAMS global forecast, Copernicus Atmosphere Monitoring Service, via <a href="https://open-meteo.com/en/docs/air-quality-api" className={A} target="_blank" rel="noreferrer">Open-Meteo</a> (CC BY 4.0). Contains modified Copernicus Atmosphere Monitoring Service information 2026; neither the European Commission nor ECMWF is responsible for any use of it. Shown only as a model estimate, never as a measurement.</li>
          <li>Map data © <a href="https://www.openstreetmap.org/copyright" className={A} target="_blank" rel="noreferrer">OpenStreetMap contributors</a> (ODbL); base map by OpenFreeMap, © OpenMapTiles.</li>
          <li>Elevation: Terrain Tiles on AWS Open Data (Mapzen; sources include SRTM).</li>
          <li>Fire data: NASA FIRMS (LANCE / Earthdata), VIIRS 375 m active fires.</li>
          <li>Routing: <a href="https://www.graphhopper.com/open-source/" className={A} target="_blank" rel="noreferrer">GraphHopper</a> (Apache 2.0).</li>
        </ul>
      </Section>

      <Section title="Code">
        <p>
          Open source under the MIT licence
          {REPO_URL && (
            <>
              {": "}
              <a href={REPO_URL} className={A} target="_blank" rel="noreferrer">source code on GitHub</a>
            </>
          )}
          .
        </p>
      </Section>
    </div>
  );
}
