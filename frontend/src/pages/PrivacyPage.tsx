import { Link } from "react-router-dom";
import { currentLang, tr } from "../i18n";

// Privacy & Terms (docs/operations.md). The Telegram part repeats docs/telegram.md; keep both
// the same when either changes. The long text stays English for now (docs/i18n.md).

// Where people reach us: the repository's GitHub Issues (public, so no personal details there).
const CONTACT_URL = "https://github.com/MA-jawad/AirNexusAI/issues";
const UPDATED = "18 Oct 2026";

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="rounded-2xl border border-neutral-200 bg-white p-4 sm:p-5 dark:border-neutral-800 dark:bg-neutral-900">
      <h2 className="text-lg font-semibold">{title}</h2>
      <div className="mt-3 space-y-3 text-sm leading-relaxed text-neutral-700 dark:text-neutral-300">{children}</div>
    </section>
  );
}

const A = "font-medium text-blue-700 underline-offset-2 hover:underline dark:text-blue-300";
const ext = { target: "_blank", rel: "noreferrer", className: A };

export default function PrivacyPage() {
  return (
    <div className="mx-auto max-w-4xl space-y-6 px-4 py-8" lang="en">
      <div>
        <h1 className="text-2xl font-bold tracking-tight sm:text-3xl" lang={currentLang()}>{tr("privacy.title")}</h1>
        {currentLang() === "te" && <p className="mt-2 text-sm text-neutral-600 dark:text-neutral-400" lang="te">{tr("privacy.englishNote")}</p>}
        <p className="mt-2 text-neutral-700 dark:text-neutral-300">
          AP Air Quality is a free student project. In short: no accounts, no ads, no tracking; we keep as
          little as we can, for as short as we can. Last updated {UPDATED}.
        </p>
      </div>

      <Section title="Health and accuracy">
        <ul className="list-disc space-y-1 pl-5">
          <li><strong>General guidance, not medical advice.</strong> The health tips follow CPCB's air-quality categories. If you have symptoms or a health condition, ask a doctor.</li>
          <li><strong>Estimates may be wrong.</strong> Values between stations, forecasts, the CAMS model estimate (shown while the station feed is paused) and the PM2.5 breathed on a route are estimates. Live station readings are not validated and can be late, paused or wrong.</li>
          <li>Routes are suggestions: check traffic, road safety and local rules yourself.</li>
          <li>The site and the assistants are provided as they are, free and without warranty, and may change or stop.</li>
        </ul>
      </Section>

      <Section title="What we store: website">
        <ul className="list-disc space-y-1 pl-5">
          <li><strong>In your browser only</strong> (we never receive it): the language, the light/dark theme and the saved "walk / cycle to school" trip stay until you clear your browser's site data; the Ask AP Air conversation is kept only while the tab is open.</li>
          <li><strong>Sent to our server when you use it:</strong> place searches, routes, and your location when you press "Use my location". They are used to answer and are not saved. Place searches are passed on to <a href="https://photon.komoot.io" {...ext}>Photon</a> (komoot, OpenStreetMap data) by our server, so Photon does not see your device.</li>
          <li><strong>Ask AP Air</strong> runs on our own computer with an open model; your questions are not sent to an outside AI service, and they are not saved after the answer.</li>
          <li>The server's window shows each request (your connection's address and what was asked) while it runs, for fixing problems; it is not written to a file.</li>
          <li>The base map comes straight from <a href="https://openfreemap.org" {...ext}>OpenFreeMap</a>, so their servers see your address like any website. "Open in Google Maps" opens Google, under Google's terms.</li>
        </ul>
      </Section>

      <Section title="What we store: Telegram bot">
        <ul className="list-disc space-y-1 pl-5">
          <li><strong>In memory:</strong> your last 3 questions and answers and a shared location, for 30 minutes (so follow-up questions work), or until you send /forget. The message times for the rate limit, for 24 hours.</li>
          <li><strong>On disk:</strong> each question or command, the answer, the tools used and how long it took, with a scrambled user number (not your name, username or Telegram id), for <strong>7 days</strong>, to fix wrong answers; then deleted. Shared locations are never written to disk.</li>
          <li>The bot's log has no message text: only the time, the scrambled user number, the kind of message and the outcome.</li>
          <li>Telegram itself keeps the chat, as with any bot; that is outside our control.</li>
        </ul>
      </Section>

      <Section title="Data sources and licences">
        <ul className="list-disc space-y-1 pl-5">
          <li>Air quality: Central Pollution Control Board (CPCB) and Andhra Pradesh Pollution Control Board (APPCB) stations, via <a href="https://openaq.org" {...ext}>OpenAQ</a> and the CPCB portal.</li>
          <li><a href="https://open-meteo.com/" {...ext}>Weather data by Open-Meteo.com</a> (CC BY 4.0); ERA5 contains modified Copernicus Climate Change Service information.</li>
          <li>CAMS global forecast, Copernicus Atmosphere Monitoring Service, via Open-Meteo (CC BY 4.0). Contains modified Copernicus Atmosphere Monitoring Service information 2026; neither the European Commission nor ECMWF is responsible for any use of it.</li>
          <li>Map data © <a href="https://www.openstreetmap.org/copyright" {...ext}>OpenStreetMap contributors</a> (ODbL); base map by OpenFreeMap, © OpenMapTiles; routing by GraphHopper (Apache 2.0).</li>
          <li>Fires: NASA FIRMS (VIIRS). Satellite NO₂, SO₂, CO and aerosols: Copernicus Sentinel-5P, MODIS and VIIRS via Google Earth Engine. Power plants: WRI Global Power Plant Database v1.3.0 (CC BY 4.0). Elevation: Terrain Tiles on AWS Open Data.</li>
          <li>News headlines belong to their publishers (The Hindu, The Hans India, Sakshi, and others found through GDELT); we show the headline with a link to the source.</li>
          <li>More detail: <Link to="/explore/about" className={A}>About & methods</Link>.</li>
        </ul>
      </Section>

      <Section title="Contact">
        <p>
          Questions, corrections or a request to delete your Telegram messages early: open an issue on{" "}
          <a href={CONTACT_URL} {...ext}>GitHub Issues</a>. Issues are public, so please do not post personal
          details or message text there.
        </p>
      </Section>
    </div>
  );
}
