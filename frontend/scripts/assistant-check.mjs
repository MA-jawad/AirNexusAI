// "Ask AP Air" chat panel check (docs/assistant.md), English and Telugu, 360 px phone and
// desktop. The chat API is replaced by a fixed answer, so this checks the website part only:
// - the chat button is in the top bar of every page;
// - asking shows the answer, the AQI and route cards with "Open on map" (to our map / trip
//   planner) and "Open in Google Maps", and the sources;
// - "busy" (503) shows the server's polite message;
// - no sideways scroll, no page errors. Saves screenshots.
// Needs the site and the API running. Usage: npm run assistant-check [-- <base url> <outDir>]
import { mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
process.env.PLAYWRIGHT_BROWSERS_PATH ??= resolve(root, ".cache/ms-playwright");
const { chromium } = await import("playwright");
const base = process.argv[2] ?? "http://127.0.0.1:5181";
const outDir = resolve(process.argv[3] ?? resolve(root, ".cache/screenshots/assistant"));
mkdirSync(outDir, { recursive: true });

const REPLY = {
  en: "The air in Vijayawada is Satisfactory (CAMS model estimate, about 37 µg/m³). Jogging is fine for most people. General guidance, not medical advice.",
  // English only (docs/assistant.md): a Telugu question gets an English answer with one line saying so.
  te: "Ask AP Air works in English for now (ప్రస్తుతం ఇంగ్లీష్‌లో మాత్రమే).\n\nThe air in Vijayawada is Satisfactory (CAMS model estimate, about 37 µg/m³). General guidance, not medical advice.",
};
const reply = (lang) => ({
  answer: REPLY[lang],
  cards: [
    { type: "aqi", place: "Vijayawada", category: "Satisfactory", aqi: null, pm25: 37.4, model: true, source: "CAMS",
      station: "Vijayawada · HB Colony", station_km: 3.2, time: "17 Oct 2026, 18:00 IST", map_link: "/map?station=3409492" },
    { type: "route", from: "Guntur", to: "Vijayawada", stops: [], mode: "two_wheeler", depart: "17 Oct 2026, 18:05 IST",
      routes: { fastest: { minutes: 52, km: 34.1, pm25_breathed_mean: 44.2 }, cleanest: { minutes: 55, km: 35.0, pm25_breathed_mean: 43.1 } },
      map_link: "/trip?route=1&from=16.30670,80.43650&fromName=Guntur&to=16.50620,80.64800&toName=Vijayawada&mode=two_wheeler&lambda=0.5&pick=cleanest",
      google_link: "https://www.google.com/maps/dir/?api=1&origin=16.30670%2C80.43650&destination=16.50620%2C80.64800&travelmode=two-wheeler" },
  ],
  sources: ["faq.md"], tool_calls: [{ name: "air_now", arguments: { place: "Vijayawada" } }], data_notes: [],
  numbers_checked: true, model: "test", seconds: 1.2, tokens_in: 1, tokens_out: 1,
});
const T = {
  en: { open: "Ask AP Air", send: "Send", map: "Open on map", google: "Open in Google Maps", busy: "busy", q: "Is it safe to jog now in Vijayawada?" },
  te: { open: "AP గాలిని అడగండి", send: "పంపు", map: "మ్యాప్‌లో చూడండి", google: "Google Mapsలో తెరవండి", busy: "బిజీ", q: "విజయవాడలో ఇప్పుడు జాగింగ్ చేయడం సురక్షితమేనా?" },
};
const VIEWS = {
  phone: { viewport: { width: 360, height: 740 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true },
  desktop: { viewport: { width: 1280, height: 800 } },
};
const PAGES = ["/", "/map", "/trip", "/news", "/explore", "/explore/forecast"];
let failures = 0;
const check = (ok, what) => {
  console.log(`${ok ? "PASS" : "FAIL"}  ${what}`);
  failures += ok ? 0 : 1;
};

const browser = await chromium.launch({ args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] });
for (const lang of ["en", "te"]) {
  for (const [view, opts] of Object.entries(VIEWS)) {
    const t = T[lang];
    const tag = `${lang} ${view}`;
    const ctx = await browser.newContext({ ...opts, serviceWorkers: "block" });
    await ctx.addInitScript((l) => localStorage.setItem("airq.lang", l), lang);
    const page = await ctx.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    let sent = null;
    let busy = false;
    await page.route("**/api/v1/assistant/chat", (route) => {
      sent = JSON.parse(route.request().postData() ?? "{}");
      return busy
        ? route.fulfill({ status: 503, contentType: "application/json",
            body: JSON.stringify({ detail: { busy: true, message: lang === "en" ? "The assistant is busy right now. Please try again in a minute." : "అసిస్టెంట్ ప్రస్తుతం బిజీగా ఉంది." } }) })
        : route.fulfill({ contentType: "application/json", body: JSON.stringify(reply(lang)) });
    });
    for (const path of PAGES) {
      await page.goto(base + path, { waitUntil: "domcontentloaded" });
      await page.waitForTimeout(600);
      check(await page.getByRole("button", { name: t.open }).isVisible(), `${tag}: chat button on ${path}`);
    }
    await page.goto(`${base}/map`, { waitUntil: "networkidle" });
    await page.getByRole("button", { name: t.open }).click();
    const panel = page.getByRole("dialog", { name: t.open });
    check(await panel.isVisible(), `${tag}: panel opens`);
    check((await panel.getByRole("button", { name: "Is it safe to jog now in Vijayawada?" }).count()) > 0, `${tag}: English example questions`);
    await page.screenshot({ path: `${outDir}/${lang}-${view}-empty.png` });
    await panel.getByRole("textbox").fill(t.q);
    await panel.getByRole("button", { name: t.send }).click();
    await panel.locator("[data-card=route]").waitFor({ timeout: 10000 });
    check(sent?.lang === lang && sent?.messages?.at(-1)?.content === t.q, `${tag}: question and language sent`);
    const shown = await panel.locator("[data-answer] p").first().innerText();
    check(shown.includes("The air in Vijayawada is Satisfactory"), `${tag}: answer shown (in English)`);
    const mapLinks = await panel.getByRole("link", { name: new RegExp(t.map) }).evaluateAll((as) => as.map((a) => a.getAttribute("href")));
    check(mapLinks.includes("/map?station=3409492") && mapLinks.some((h) => h.startsWith("/trip?route=1")), `${tag}: "Open on map" links (${mapLinks.length})`);
    const g = await panel.getByRole("link", { name: new RegExp(t.google) }).getAttribute("href");
    check(g?.startsWith("https://www.google.com/maps/dir/"), `${tag}: Google Maps link`);
    check((await panel.getByText("faq.md").count()) > 0, `${tag}: sources shown`);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    check(overflow <= 0, `${tag}: no sideways scroll (${overflow}px)`);
    await page.screenshot({ path: `${outDir}/${lang}-${view}-answer.png` });
    // The trip link opens the planner with the route.
    await panel.getByRole("link", { name: new RegExp(t.map) }).last().click();
    await page.waitForTimeout(1500);
    check(page.url().includes("/trip?route=1"), `${tag}: route card opens the trip planner`);
    // Busy: the server's polite message.
    busy = true;
    if (!(await page.getByRole("dialog").count())) await page.getByRole("button", { name: t.open }).click();
    await page.getByRole("dialog").getByRole("textbox").fill(t.q);
    await page.getByRole("dialog").getByRole("button", { name: t.send }).click();
    await page.waitForTimeout(800);
    check((await page.getByRole("dialog").getByText(t.busy).count()) > 0, `${tag}: busy message shown`);
    await page.screenshot({ path: `${outDir}/${lang}-${view}-busy.png` });
    check(errors.length === 0, `${tag}: no page errors ${errors.join("; ")}`);
    await ctx.close();
  }
}
await browser.close();
console.log(failures ? `${failures} FAILED` : "all passed");
process.exitCode = failures ? 1 : 0;
