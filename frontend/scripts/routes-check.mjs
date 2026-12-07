// Browser check of the route planner (Map page), phone and desktop, with screenshots.
// Needs the site, the API and GraphHopper running (e.g. scripts/dev.sh with the router).
// The address search is answered by this script (fixed places), so it never calls Photon.
// Usage: npm run routes-check [-- <base url> <outDir>]   (default http://127.0.0.1:5181)
import { mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
process.env.PLAYWRIGHT_BROWSERS_PATH ??= resolve(root, ".cache/ms-playwright");
const { chromium } = await import("playwright");

const base = process.argv[2] ?? "http://127.0.0.1:5181";
const outDir = resolve(process.argv[3] ?? resolve(root, ".cache/screenshots/routes-v2"));
mkdirSync(outDir, { recursive: true });

// Places without a station (stations come first in the suggestions and need no search).
const PLACES = {
  ongole: { name: "Ongole", detail: "Prakasam, Andhra Pradesh", lat: 15.5057, lon: 80.0499, kind: "city" },
  nandyal: { name: "Nandyal", detail: "Andhra Pradesh", lat: 15.4786, lon: 78.4836, kind: "city" },
};
const REVERSE = { name: "Test Road", detail: "Somewhere, Andhra Pradesh", lat: 0, lon: 0, kind: "road" };

let failures = 0;
const check = (ok, what) => {
  console.log(`${ok ? "PASS" : "FAIL"}  ${what}`);
  if (!ok) failures++;
};

const browser = await chromium.launch({ args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] });

async function newPage(options) {
  const ctx = await browser.newContext({ ...options, serviceWorkers: "block" });
  // One grant per origin replaces the earlier ones: keep the context's (e.g. geolocation).
  await ctx.grantPermissions([...(options.permissions ?? []), "clipboard-read", "clipboard-write"], { origin: base });
  const page = await ctx.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  let searches = 0;
  await page.route("**/api/v1/geocode/search**", (r) => {
    searches++;
    const q = new URL(r.request().url()).searchParams.get("q").toLowerCase();
    const hits = Object.entries(PLACES).filter(([k]) => k.startsWith(q.slice(0, 4))).map(([, v]) => v);
    return r.fulfill({ json: hits });
  });
  await page.route("**/api/v1/geocode/reverse**", (r) => r.fulfill({ json: REVERSE }));
  return { ctx, page, errors, searches: () => searches };
}

const planner = (page) => page.locator('section[aria-label="Healthy routes"]');
const cards = (page) => planner(page).getByRole("button", { name: /^(Fastest|Balanced|Cleanest)/ });

async function pickPlace(page, role, text, name) {
  const box = planner(page).getByRole("combobox", { name: role });
  await box.click();
  await box.fill(text);
  const option = page.getByRole("option", { name: new RegExp(name) }).first();
  await option.waitFor({ timeout: 5000 });
  await option.click();
}

// The best-time line: "Best: 09:30 (−13 %) · Also good: 18:00 (−9 %)" or "Leaving now is fine".
const bestLine = (page) => planner(page).getByText(/^(Best:|Leaving now is fine)/).first();

// "ⓘ How is this calculated?": a popup of at most 3 lines with the formula.
async function howCheck(page, tag) {
  await planner(page).getByRole("button", { name: "How is this calculated?" }).click();
  const pop = page.getByRole("dialog", { name: "How is this calculated?" });
  await pop.waitFor({ timeout: 3000 });
  const lines = await pop.evaluate((el) => {
    const lh = parseFloat(getComputedStyle(el).lineHeight);
    const pad = parseFloat(getComputedStyle(el).paddingTop) + parseFloat(getComputedStyle(el).paddingBottom);
    return Math.round((el.getBoundingClientRect().height - pad - 2) / lh);
  });
  check((await pop.innerText()).includes("Pollution = PM2.5") && lines <= 3, `${tag}: "How is this calculated?" popup, ${lines} lines`);
  await page.screenshot({ path: `${outDir}/${tag}-how.png` });
  await page.keyboard.press("Escape");
  await pop.waitFor({ state: "detached", timeout: 2000 }).catch(() => {});
  return pop;
}

// ---------------------------------------------------------------- phone
{
  const { ctx, page, errors, searches } = await newPage({
    viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true,
  });
  await page.goto(`${base}/map`, { waitUntil: "networkidle" });
  await page.getByRole("button", { name: "Routes" }).click();
  await page.screenshot({ path: `${outDir}/phone-1-empty.png` });
  await pickPlace(page, "From", "Nandy", "Nandyal");
  await pickPlace(page, "To", "Ongol", "Ongole");
  check(searches() >= 2, `phone: address search asked (${searches()} requests, after typing pauses)`);
  await cards(page).first().waitFor({ timeout: 20000 });
  await page.waitForTimeout(1200);
  {
    // One card per distinct road; when two or three choices share a road, a plain note says so.
    const n = await cards(page).count();
    const note = await planner(page).getByText(/same road/).count();
    check(n >= 1 && n <= 3 && (n === 3 || note > 0), `phone: ${n} route card(s), same-road note: ${note > 0}`);
    check((await planner(page).getByText(/PM2\.5 [\d.]+ µg\/m³·h/).count()) >= n, "phone: every card shows its PM2.5 dose");
  }
  check(await planner(page).getByText("Nandyal → Ongole").isVisible(), "phone: places folded into one summary line");
  const sheet = await planner(page).boundingBox();
  check(sheet.height < 844 * 0.5, `phone: results sheet leaves the map free (${Math.round(sheet.height)} px of 844)`);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  check(overflow <= 0, "phone: no sideways scroll");
  await page.screenshot({ path: `${outDir}/phone-2-routes.png` });
  check(await bestLine(page).isVisible(), `phone: best time(s) to leave in the results (${await bestLine(page).innerText().catch(() => "-")})`);
  await howCheck(page, "phone");
  await planner(page).getByRole("button", { name: /^More/ }).click();
  await page.waitForTimeout(400);
  check(await planner(page).getByRole("slider").isVisible(), "phone: More shows the balance slider");
  await page.screenshot({ path: `${outDir}/phone-3-more.png` });
  await planner(page).getByRole("button", { name: "Map" }).click();
  await page.waitForTimeout(900);
  const mini = await planner(page).boundingBox();
  check(mini.height < 140, `phone: Map leaves one line (${Math.round(mini.height)} px)`);
  await page.screenshot({ path: `${outDir}/phone-4-map.png` });
  check(errors.length === 0, `phone: no page errors ${errors.join("; ")}`);
  await ctx.close();
}

// ---------------------------------------------------------------- phone: taps on the map
{
  const { ctx, page, errors } = await newPage({
    viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true,
  });
  await page.goto(`${base}/trip`, { waitUntil: "networkidle" });
  await page.waitForFunction(() => window.__airqMap?.loaded());
  const map = page.locator(".maplibregl-canvas");
  const box = await map.boundingBox();
  await page.touchscreen.tap(box.x + box.width * 0.4, box.y + 60);
  await page.waitForTimeout(700);
  check((await planner(page).getByRole("combobox", { name: "From", exact: true }).inputValue()) === "Test Road", "phone: 1st tap on the map sets A (named by the reverse search)");
  await page.touchscreen.tap(box.x + box.width * 0.7, box.y + 110);
  await page.waitForTimeout(700);
  const sp = new URL(page.url()).searchParams;
  check(sp.get("to") != null && sp.get("toName") === "Test Road", `phone: 2nd tap sets B (${sp.get("toName")})`);
  check((await page.locator(".maplibregl-marker").count()) >= 2, "phone: pins A and B on the map");
  await page.screenshot({ path: `${outDir}/phone-0-taps.png` });
  check(errors.length === 0, `phone (taps): no page errors ${errors.join("; ")}`);
  await ctx.close();
}

// ---------------------------------------------------------------- phone: my location
{
  const { ctx, page, errors } = await newPage({
    viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true,
    geolocation: { latitude: 16.5175, longitude: 80.6198 }, permissions: ["geolocation"],
  });
  await page.goto(`${base}/map`, { waitUntil: "networkidle" });
  await page.getByRole("button", { name: "Routes" }).click();
  await planner(page).getByRole("button", { name: "Use my location as the start" }).click();
  const from = planner(page).getByRole("combobox", { name: "From", exact: true });
  // Wait for the reverse search to name the spot ("My location" first, then the address).
  await page.waitForFunction((el) => el.value.startsWith("My location: "), await from.elementHandle(), { timeout: 10000 }).catch(() => {});
  check((await from.inputValue()) === "My location: Test Road", `phone: GPS start named by the reverse search (${await from.inputValue()})`);
  check(errors.length === 0, `phone (location): no page errors ${errors.join("; ")}`);
  await ctx.close();
}

// ---------------------------------------------------------------- desktop
{
  const { ctx, page, errors } = await newPage({ viewport: { width: 1280, height: 800 } });
  // An old station link (first planner) still opens: Vijayawada -> Visakhapatnam.
  await page.goto(`${base}/map?route=1&from=3409493&to=5628&mode=car&lambda=0.7`, { waitUntil: "networkidle" });
  await cards(page).first().waitFor({ timeout: 20000 });
  check((await planner(page).getByRole("combobox", { name: "From", exact: true }).inputValue()).startsWith("Vijayawada"), "desktop: old station link restored");
  // A and B are set: map clicks add stops before B.
  const map = page.locator(".maplibregl-canvas");
  const box = await map.boundingBox();
  await page.mouse.click(box.x + box.width * 0.45, box.y + box.height * 0.55);
  await page.waitForTimeout(600);
  check((await planner(page).getByRole("combobox", { name: "Stop 1" }).inputValue()) === "Test Road", "desktop: a map click adds a stop before B, named by the reverse search");
  await page.mouse.click(box.x + box.width * 0.5, box.y + box.height * 0.35);
  await page.waitForTimeout(400);
  const stops = () => page.evaluate(() => new URL(location.href).searchParams.getAll("stop"));
  const before = await stops();
  check(before.length === 2, `desktop: two stops in the link (${before.length})`);
  // Reorder: keyboard on the second stop's handle, then drag it back with the mouse.
  await planner(page).getByRole("button", { name: /Move stop 2/ }).focus();
  await page.keyboard.press("ArrowUp");
  await page.waitForTimeout(300);
  const swapped = await stops();
  check(swapped[0] === before[1] && swapped[1] === before[0], "desktop: arrow key moves a stop up");
  const handle = planner(page).getByRole("button", { name: /Move stop 1/ });
  const hb = await handle.boundingBox();
  await page.mouse.move(hb.x + hb.width / 2, hb.y + hb.height / 2);
  await page.mouse.down();
  await page.mouse.move(hb.x + hb.width / 2, hb.y + hb.height / 2 + 30, { steps: 5 });
  await page.mouse.move(hb.x + hb.width / 2, hb.y + hb.height / 2 + 60, { steps: 5 });
  await page.mouse.up();
  await page.waitForTimeout(300);
  const dragged = await stops();
  check(dragged[0] === before[0] && dragged[1] === before[1], "desktop: dragging a stop reorders it");
  await page.waitForResponse((r) => r.url().includes("/routes/plan") && r.status() === 200, { timeout: 20000 }).catch(() => null);
  await page.waitForTimeout(800);
  // Two-wheeler: the mode factor shows in plain words.
  const replanned = page.waitForResponse((r) => r.url().includes("/routes/plan"), { timeout: 20000 });
  await planner(page).getByRole("button", { name: "Two-wheeler" }).click();
  await replanned; // waiting from before the click: a fast answer is not missed
  await page.waitForTimeout(800);
  await planner(page).getByRole("button", { name: "How is this calculated?" }).click();
  check(await page.getByRole("dialog", { name: "How is this calculated?" }).getByText("Two-wheeler: 1.3×").isVisible(), "desktop: two-wheeler factor 1.3 behind ⓘ");
  await page.keyboard.press("Escape");
  const href = await planner(page).getByRole("link", { name: "Open in Google Maps" }).getAttribute("href");
  const g = new URL(href);
  check(g.searchParams.get("api") === "1" && g.searchParams.get("travelmode") === "two-wheeler", "desktop: Google Maps link (api=1, two-wheeler)");
  check((g.searchParams.get("waypoints") ?? "").split("|").length >= 2, `desktop: Google Maps waypoints include the stops (${g.searchParams.get("waypoints")})`);
  // Best time to leave: found by itself; a tap on a time plans the trip for it.
  await bestLine(page).waitFor({ timeout: 30000 });
  const bestText = (await bestLine(page).innerText()).replace(/\s+/g, " ");
  check(/^(Best: \d\d:\d\d \(−\d+ %\)( · Also good: \d\d:\d\d \(−\d+ %\))?|Leaving now is fine)$/.test(bestText), `desktop: best-time line (${bestText})`);
  const times = planner(page).getByRole("button", { name: /^Plan for / });
  if (await times.count()) {
    const replan = page.waitForResponse((r) => r.url().includes("/routes/plan"), { timeout: 20000 });
    await times.first().click();
    await replan;
    check((await times.first().getAttribute("aria-pressed")) === "true" && new URL(page.url()).searchParams.has("depart"), "desktop: tapping a best time plans the trip for that time");
  }
  await howCheck(page, "desktop");
  await page.screenshot({ path: `${outDir}/desktop-1-trip.png` });
  // Share: the link restores the same trip.
  await planner(page).getByRole("button", { name: "Share" }).click();
  const link = await page.evaluate(() => navigator.clipboard.readText());
  check(link.includes("stop=") && link.includes("mode=two_wheeler"), "desktop: Share copies the trip link");
  await page.goto(link, { waitUntil: "networkidle" });
  await cards(page).first().waitFor({ timeout: 20000 });
  check((await planner(page).getByRole("combobox", { name: /^Stop/ }).count()) === 2, "desktop: the shared link restores both stops");
  await page.screenshot({ path: `${outDir}/desktop-2-restored.png` });
  // Clear, then click A and B; a tap on a pin removes it; a pin can be dragged.
  await planner(page).getByRole("button", { name: "Clear", exact: true }).click();
  await page.waitForTimeout(300);
  check((await page.locator(".maplibregl-marker").count()) === 0 && (await planner(page).getByRole("combobox", { name: /^Stop/ }).count()) === 0,
    "desktop: Clear removes every place");
  const b2 = await page.locator(".maplibregl-canvas").boundingBox();
  await page.mouse.click(b2.x + b2.width * 0.3, b2.y + b2.height * 0.5);
  await page.waitForTimeout(500);
  await page.mouse.click(b2.x + b2.width * 0.55, b2.y + b2.height * 0.4);
  await page.waitForTimeout(500);
  await page.mouse.click(b2.x + b2.width * 0.45, b2.y + b2.height * 0.6);
  await page.waitForTimeout(500);
  const from = planner(page).getByRole("combobox", { name: "From", exact: true });
  check((await from.inputValue()) === "Test Road" && (await planner(page).getByRole("combobox", { name: "To", exact: true }).inputValue()) === "Test Road"
    && (await planner(page).getByRole("combobox", { name: "Stop 1" }).count()) === 1, "desktop: clicks set A, then B, then a stop before B");
  const url0 = new URL(page.url()).searchParams.get("from");
  const pinA = page.getByRole("button", { name: /^From: / });
  const pa = await pinA.boundingBox();
  await page.mouse.move(pa.x + pa.width / 2, pa.y + pa.height / 2);
  await page.mouse.down();
  await page.mouse.move(pa.x + pa.width / 2 + 40, pa.y + pa.height / 2 + 30, { steps: 8 });
  await page.mouse.up();
  await page.waitForTimeout(600);
  const url1 = new URL(page.url()).searchParams.get("from");
  check(url1 != null && url1 !== url0 && (await from.inputValue()) === "Test Road", `desktop: dragging pin A moves it (${url0} -> ${url1})`);
  await page.getByRole("button", { name: /^Stop 1: / }).click();
  await page.waitForTimeout(400);
  check((await planner(page).getByRole("combobox", { name: /^Stop/ }).count()) === 0, "desktop: a tap on a stop's pin removes it");
  await page.getByRole("button", { name: /^From: / }).click();
  await page.waitForTimeout(400);
  check((await from.inputValue()) === "", "desktop: a tap on pin A empties the start");
  await page.mouse.click(b2.x + b2.width * 0.35, b2.y + b2.height * 0.45);
  await page.waitForTimeout(500);
  check((await from.inputValue()) === "Test Road", "desktop: the next click sets A again");
  check(errors.length === 0, `desktop: no page errors ${errors.join("; ")}`);
  await page.screenshot({ path: `${outDir}/desktop-3-clicks.png` });
  await ctx.close();
}

await browser.close();
console.log(failures ? `${failures} FAILED` : "all passed");
process.exitCode = failures ? 1 : 0;
