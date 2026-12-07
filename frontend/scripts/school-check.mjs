// School-trip check (docs/routing_city.md): a walk from Krishna Lanka to a school in
// Vijayawada at 08:00 IST, in English and Telugu, on a 360 px phone and a desktop. Checks
// the quiet-street comparison, saving Home / School on the device, showing the quiet route,
// and the street-scale city surface when zoomed in. Saves screenshots.
// Needs the site (dev server), the API and GraphHopper (with foot_quiet). Usage:
//   npm run school-check [-- <base url> <outDir>]
import { mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
process.env.PLAYWRIGHT_BROWSERS_PATH ??= resolve(root, ".cache/ms-playwright");
const { chromium } = await import("playwright");
const base = process.argv[2] ?? "http://127.0.0.1:5181";
const outDir = resolve(process.argv[3] ?? resolve(root, ".cache/screenshots/school"));
mkdirSync(outDir, { recursive: true });

// Next 08:00 IST.
const IST = 5.5 * 3_600_000;
const local = new Date(Date.now() + IST);
let depart = Date.UTC(local.getUTCFullYear(), local.getUTCMonth(), local.getUTCDate(), 8, 0) - IST;
if (depart < Date.now() + 60_000) depart += 86_400_000;
const q = new URLSearchParams({
  route: "1", from: "16.50689,80.622552", fromName: "Krishna Lanka", to: "16.51631,80.61489",
  toName: "St. Anthony school", mode: "walk", lambda: "0.5", depart: new Date(depart).toISOString(), pick: "balanced",
});
const T = {
  en: { quiet: "Quiet streets", busy: "busy road", school: "Walk / cycle to school", saveHome: "Save the start as Home", show: "Show it on the map", hide: "Show the chosen route again", city: "street-scale estimate" },
  te: { quiet: "ప్రశాంత వీధులు", busy: "రద్దీ రోడ్డు", school: "బడికి నడక / సైకిల్", saveHome: "ప్రారంభాన్ని ఇల్లుగా సేవ్ చేయి", show: "మ్యాప్‌లో చూపించు", hide: "ఎంచుకున్న మార్గాన్ని మళ్లీ చూపించు", city: "వీధి స్థాయి అంచనా" },
};
const VIEWS = {
  phone: { viewport: { width: 360, height: 740 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true },
  desktop: { viewport: { width: 1280, height: 800 } },
};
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
    await page.goto(`${base}/map?${q}`, { waitUntil: "networkidle" });
    await page.waitForResponse((r) => r.url().includes("/routes/plan"), { timeout: 60_000 }).catch(() => null);
    await page.waitForTimeout(2500);
    const planner = page.locator("section").filter({ hasText: t.quiet }).first();
    check((await planner.count()) > 0, `${tag}: quiet-street comparison shown`);
    // The busy road avoided is in the quiet streets' ⓘ.
    await page.getByRole("button", { name: new RegExp(t.quiet) }).first().click();
    const pop = page.getByRole("dialog", { name: t.quiet });
    await pop.waitFor({ timeout: 3000 }).catch(() => {});
    check(((await pop.innerText().catch(() => "")) || "").includes(t.busy), `${tag}: says how much busy road is avoided (behind ⓘ)`);
    await page.keyboard.press("Escape");
    await page.screenshot({ path: `${outDir}/${lang}-${view}-compare.png` });
    // Show the quiet route on the map.
    const show = page.getByRole("button", { name: t.show });
    if (await show.count()) {
      await show.first().click();
      await page.waitForTimeout(800);
      check((await page.getByRole("button", { name: t.hide, pressed: true }).count()) > 0, `${tag}: quiet route shown on the map`);
      await page.screenshot({ path: `${outDir}/${lang}-${view}-quiet-route.png` });
    } else check(false, `${tag}: "show quiet route" button`);
    // School preset: save Home, reload, still saved.
    if (view === "desktop") {
      await page.getByRole("button", { name: t.school }).click();
      await page.getByRole("button", { name: t.saveHome }).click();
      await page.reload({ waitUntil: "networkidle" });
      const saved = await page.evaluate(() => localStorage.getItem("airq.schoolTrip"));
      check(saved != null && saved.includes("Krishna Lanka"), `${tag}: Home saved on the device`);
      await page.getByRole("button", { name: t.school }).click();
      await page.waitForTimeout(500);
      check((await page.getByRole("button", { name: "08:00" }).count()) > 0, `${tag}: school departure times offered`);
      await page.screenshot({ path: `${outDir}/${lang}-${view}-school.png` });
    }
    // Zoom into Vijayawada: the street-scale surface and its note.
    await page.goto(`${base}/map`, { waitUntil: "networkidle" });
    await page.waitForFunction(() => window.__airqMap?.loaded());
    // Phones re-frame AP when the boxes change size, until the user moves the map; a
    // scripted move does not count, so send the "move started by the user" event first.
    await page.evaluate(() => window.__airqMap.fire("movestart", { originalEvent: new Event("touchstart") }));
    // The street-level surface is an expert layer: "More layers", then its switch.
    await page.getByRole("button", { name: lang === "en" ? "More layers" : "మరిన్ని పొరలు" }).click();
    await page.getByRole("checkbox", { name: lang === "en" ? "Street-level PM2.5" : "వీధి స్థాయి PM2.5" }).check();
    await page.waitForTimeout(2000);
    await page.evaluate(() => window.__airqMap.jumpTo({ center: [80.625, 16.515], zoom: 12 }));
    await page.waitForTimeout(2500);
    const body = (await page.locator("body").innerText()).replace(/\s+/g, " ");
    check(body.toLowerCase().includes(t.city.toLowerCase()), `${tag}: street-scale surface note when zoomed in`);
    await page.screenshot({ path: `${outDir}/${lang}-${view}-city-surface.png` });
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    check(overflow <= 0, `${tag}: no sideways scroll (${overflow}px)`);
    check(errors.length === 0, `${tag}: no page errors ${errors.join("; ")}`);
    await ctx.close();
  }
}
await browser.close();
console.log(failures ? `${failures} FAILED` : "all passed");
process.exitCode = failures ? 1 : 0;
