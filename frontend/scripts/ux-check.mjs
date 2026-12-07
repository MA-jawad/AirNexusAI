// Simple-site check (docs/ux_v2.md), English and Telugu, 360 px phone and desktop:
// - Home (the page from before UX v2, restored): headline, quick stats, map preview, health
//   advice, section cards; its links point to the new addresses;
// - navigation: five pages (a bottom bar on phones), nothing cut off, no sideways scroll;
// - old addresses redirect (/forecast, /about, /visualization, /?station=...);
// - map: simple by default, expert layers behind "More layers";
// - Plan trip opens the planner; /trip?school=1 opens the school preset;
// - Explore lists the expert pages and each one opens.
// Saves screenshots. Needs the site and the API running. Usage:
//   npm run ux-check [-- <base url> <outDir>]
import { mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
process.env.PLAYWRIGHT_BROWSERS_PATH ??= resolve(root, ".cache/ms-playwright");
const { chromium } = await import("playwright");
const base = process.argv[2] ?? "http://127.0.0.1:5181";
const outDir = resolve(process.argv[3] ?? resolve(root, ".cache/screenshots/ux"));
mkdirSync(outDir, { recursive: true });

const T = {
  en: { title: "Air Pollution Spatio-Temporal Map for Andhra Pradesh", now: "Right now", here: "What is here",
        preview: "Open the full map", health: "Health advice", cams: "Model estimate (CAMS)", basis: "Based on the CAMS model estimate", more: "More layers", industries: "Industries (OSM)", explore: "Explore",
        schoolTitle: /school/i },
  te: { title: "ఆంధ్రప్రదేశ్ గాలి కాలుష్య స్థల-కాల మ్యాప్", now: "ప్రస్తుతం", here: "ఇక్కడ ఏముంది",
        preview: "పూర్తి మ్యాప్ తెరవండి", health: "ఆరోగ్య సూచనలు", cams: "మోడల్ అంచనా (CAMS)", basis: "CAMS మోడల్ అంచనా ఆధారంగా", more: "మరిన్ని పొరలు", industries: "పరిశ్రమలు (OSM)", explore: "అన్వేషణ",
        schoolTitle: /బడి/ },
};
const VIEWS = {
  phone: { viewport: { width: 360, height: 740 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true },
  desktop: { viewport: { width: 1280, height: 800 } },
};
const EXPLORE = ["/explore/forecast", "/explore/data", "/explore/industries", "/explore/about", "/explore/privacy", "/explore/visualization"];
let failures = 0;
const check = (ok, what) => {
  console.log(`${ok ? "PASS" : "FAIL"}  ${what}`);
  failures += ok ? 0 : 1;
};
const layout = (page) =>
  page.evaluate(() => {
    const items = [...document.querySelectorAll("nav a, nav button")].filter((el) => el.getBoundingClientRect().width > 0);
    return {
      overflow: document.documentElement.scrollWidth - innerWidth,
      clipped: items.filter((el) => el.getBoundingClientRect().right > innerWidth + 1).map((el) => el.textContent),
      placeholders: (document.body.innerText.match(/\{[a-z]+\}/g) ?? []).slice(0, 3),
    };
  });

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

    // Home: the restored page, with links to the new addresses.
    await page.goto(`${base}/`, { waitUntil: "networkidle" });
    await page.waitForTimeout(2500);
    check(await page.getByRole("heading", { name: t.title }).isVisible(), `${tag}: Home headline`);
    check(await page.getByRole("region", { name: t.now }).isVisible(), `${tag}: quick stats`);
    check(await page.getByRole("link", { name: t.preview }).isVisible(), `${tag}: map preview`);
    check(await page.getByRole("region", { name: t.here }).isVisible(), `${tag}: section cards`);
    // The feed is old (> 3 h) on the test data: no CAMS card on Home (the Map has the note),
    // and the health advice says it is based on the CAMS estimate.
    check((await page.getByText(t.cams).count()) === 0, `${tag}: no CAMS card on Home`);
    const advice = page.getByRole("region", { name: t.health });
    check((await advice.isVisible()) && (await advice.innerText()).includes(t.basis), `${tag}: health advice says it is based on CAMS`);
    const hrefs = await page.locator("main a").evaluateAll((as) => as.map((a) => a.getAttribute("href")));
    for (const h of ["/trip", "/explore/forecast", "/map", "/explore/data"]) check(hrefs.includes(h), `${tag}: Home links to ${h}`);
    check(!hrefs.some((h) => ["/forecast", "/explore", "/about", "/visualization"].includes(h)), `${tag}: no old addresses on Home (${hrefs.join(" ")})`);
    if (view === "phone") {
      const bottom = page.locator("nav").last();
      check((await bottom.locator("a").count()) === 5 && (await bottom.isVisible()), `${tag}: bottom bar with five pages`);
    }
    let l = await layout(page);
    check(l.overflow <= 0 && l.clipped.length === 0 && l.placeholders.length === 0, `${tag}: Home fits (overflow ${l.overflow}, cut off: ${l.clipped.join(",")}, ${l.placeholders.join(" ")})`);
    await page.screenshot({ path: `${outDir}/${lang}-${view}-home.png`, fullPage: true });

    // Map: simple by default; expert layers behind "More layers".
    await page.goto(`${base}/map`, { waitUntil: "networkidle" });
    await page.waitForTimeout(2000);
    const more = page.getByRole("button", { name: t.more });
    check((await more.getAttribute("aria-expanded")) === "false" && !(await page.getByRole("checkbox", { name: t.industries }).isVisible()),
      `${tag}: map simple by default`);
    check((await page.getByText(t.cams).count()) > 0, `${tag}: CAMS note on the map`);
    await page.screenshot({ path: `${outDir}/${lang}-${view}-map.png` });
    await more.click();
    check(await page.getByRole("checkbox", { name: t.industries }).isVisible(), `${tag}: More layers shows the expert layers`);
    await page.screenshot({ path: `${outDir}/${lang}-${view}-map-more.png` });
    l = await layout(page);
    check(l.overflow <= 0 && l.clipped.length === 0, `${tag}: map fits`);

    // Plan trip, and the school preset from Home's button.
    await page.goto(`${base}/trip`, { waitUntil: "networkidle" });
    await page.waitForTimeout(1500);
    check((await page.getByRole("combobox").count()) >= 2, `${tag}: Plan trip opens the planner`);
    await page.screenshot({ path: `${outDir}/${lang}-${view}-trip.png` });
    await page.goto(`${base}/trip?school=1`, { waitUntil: "networkidle" });
    await page.waitForTimeout(1500);
    const walk = await page.locator('[aria-pressed="true"]').allInnerTexts();
    check(page.url().includes("/trip") && (await page.getByText(t.schoolTitle).first().isVisible()) && walk.length > 0,
      `${tag}: school preset opens (pressed: ${walk.join(", ")})`);
    await page.screenshot({ path: `${outDir}/${lang}-${view}-school.png` });

    // Explore: the hub and every page.
    await page.goto(`${base}/explore`, { waitUntil: "networkidle" });
    check((await page.locator("main li a[href^='/explore/']").count()) === EXPLORE.length, `${tag}: Explore lists ${EXPLORE.length} pages`);
    check((await page.locator("main footer a[href='/explore/privacy']").count()) === 1, `${tag}: footer links Privacy & Terms`);
    await page.screenshot({ path: `${outDir}/${lang}-${view}-explore.png`, fullPage: true });
    for (const path of EXPLORE) {
      await page.goto(base + path, { waitUntil: "networkidle" });
      await page.waitForTimeout(800);
      const ok = path.endsWith("visualization") || (await page.getByRole("link", { name: new RegExp(t.explore) }).first().isVisible());
      l = await layout(page);
      check(ok && l.overflow <= 0, `${tag}: ${path} opens with a way back (overflow ${l.overflow})`);
      if (path.endsWith("industries")) await page.screenshot({ path: `${outDir}/${lang}-${view}-explore-industries.png`, fullPage: true });
      if (path.endsWith("privacy")) {
        const body = await page.locator("main").innerText();
        check(["not medical advice", "Estimates may be wrong", "7 days", "OpenStreetMap"].every((w) => body.includes(w)),
          `${tag}: Privacy & Terms has the key facts`);
        const mail = await page.locator("main a[href^='mailto:']").first().getAttribute("href").catch(() => null);
        check(/^mailto:[^@\s]+@[^@\s]+\.\w+$/.test(mail ?? "") && body.includes(mail.slice(7)), `${tag}: Privacy & Terms shows the contact email`);
        await page.screenshot({ path: `${outDir}/${lang}-${view}-privacy.png`, fullPage: true });
      }
    }
    check(errors.length === 0, `${tag}: no page errors ${errors.join("; ")}`);
    await ctx.close();
  }
}

// Old addresses keep working.
{
  const ctx = await browser.newContext({ ...VIEWS.desktop, serviceWorkers: "block" });
  const page = await ctx.newPage();
  for (const [from, to] of [
    ["/forecast", "/explore/forecast"],
    ["/about", "/explore/about"],
    ["/visualization?date=2026-01-29", "/explore/visualization?date=2026-01-29"],
    ["/?station=5628", "/map?station=5628"],
    ["/map?route=1&from=3409493&to=5628&mode=car&lambda=0.7", "/map?route=1"],
  ]) {
    await page.goto(base + from, { waitUntil: "networkidle" });
    await page.waitForTimeout(500);
    const url = new URL(page.url());
    check(`${url.pathname}${url.search}`.startsWith(to), `redirect ${from} -> ${url.pathname}${url.search}`);
  }
  // A link that switches a layer on opens "More layers".
  await page.goto(`${base}/map?layers=industries`, { waitUntil: "networkidle" });
  await page.waitForTimeout(1500);
  check(await page.getByRole("checkbox", { name: /Industries/ }).isChecked(), "/map?layers=industries: industries on");
  await ctx.close();
}

// "Estimate uses stations + satellite" (docs/map_method.md): the satellite switch is off,
// so the API's answer is given a satellite day here to check the map's note shows it.
for (const [view, opts] of Object.entries(VIEWS)) {
  const ctx = await browser.newContext({ ...opts, serviceWorkers: "block" });
  const page = await ctx.newPage();
  await page.route("**/api/v1/grid/heatmap**", async (route) => {
    const res = await route.fetch();
    const body = await res.json();
    await route.fulfill({ response: res, json: { ...body, satellite_day: body.date } });
  });
  await page.goto(`${base}/map`, { waitUntil: "networkidle" });
  await page.waitForTimeout(2000);
  const note = page.getByText(/Estimate uses stations \+ satellite \(satellite of /);
  const shown = await Promise.all((await note.all()).map((n) => n.isVisible()));
  check(shown.includes(true), `${view}: map says "stations + satellite" with the satellite day`);
  await page.screenshot({ path: `${outDir}/en-${view}-map-satellite-note.png` });
  await ctx.close();
}
await browser.close();
console.log(failures ? `${failures} FAILED` : "all passed");
process.exitCode = failures ? 1 : 0;
