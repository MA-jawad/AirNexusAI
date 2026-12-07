// Industries layer check: state, district and city zoom on a 360 px phone and a desktop, in
// English and Telugu; taps a site and checks its details card. Saves screenshots.
// Needs the site (dev server) and the API running. Usage:
//   npm run industries-check [-- <base url> <outDir>]
import { mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
process.env.PLAYWRIGHT_BROWSERS_PATH ??= resolve(root, ".cache/ms-playwright");
const { chromium } = await import("playwright");
const base = process.argv[2] ?? "http://127.0.0.1:5181";
const outDir = resolve(process.argv[3] ?? resolve(root, ".cache/screenshots/industries"));
mkdirSync(outDir, { recursive: true });

const VIEWS = {
  phone: { viewport: { width: 360, height: 740 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true },
  desktop: { viewport: { width: 1280, height: 800 } },
};
// State view = the map's opening view; district and city around Visakhapatnam's industries.
const ZOOMS = { state: null, district: { center: [83.15, 17.68], zoom: 9.6 }, city: { center: [83.09, 17.65], zoom: 11.6 } };
const LABEL = { en: /Industries/, te: /పరిశ్రమలు/ };
const CARD_TEXT = { en: "Typical pollutants", te: "కాలుష్యకాలు" };

let failures = 0;
const check = (ok, what) => {
  console.log(`${ok ? "PASS" : "FAIL"}  ${what}`);
  failures += ok ? 0 : 1;
};

const browser = await chromium.launch({ args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] });
for (const lang of ["en", "te"]) {
  for (const [view, opts] of Object.entries(VIEWS)) {
    const ctx = await browser.newContext({ ...opts, serviceWorkers: "block" });
    await ctx.addInitScript((l) => localStorage.setItem("airq.lang", l), lang);
    const page = await ctx.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.goto(`${base}/map`, { waitUntil: "networkidle" });
    await page.waitForFunction(() => window.__airqMap?.loaded());
    const layers = page.locator('section[aria-label]').filter({ has: page.locator('input[type="checkbox"]') }).first();
    // Industries is an expert layer, behind "More layers".
    await page.getByRole("button", { name: lang === "en" ? "More layers" : "మరిన్ని పొరలు" }).click();
    const box = page.getByRole("checkbox", { name: LABEL[lang] });
    await box.check();
    await page.waitForResponse((r) => r.url().includes("/industries"));
    await page.waitForTimeout(1500);
    const tag = `${lang} ${view}`;
    const legend = await page.getByText(lang === "en" ? "Coal power plant" : "బొగ్గు విద్యుత్ కేంద్రం").count();
    check(legend > 0, `${tag}: legend lists the types`);
    await page.screenshot({ path: `${outDir}/${lang}-${view}-legend.png` });
    // Fold "More layers" again on phones so the map is visible.
    if (view === "phone") await page.getByRole("button", { name: lang === "en" ? "More layers" : "మరిన్ని పొరలు" }).click();
    const counts = {};
    for (const [zname, z] of Object.entries(ZOOMS)) {
      if (z) await page.evaluate((v) => window.__airqMap.jumpTo(v), z);
      await page.waitForTimeout(1500);
      counts[zname] = await page.evaluate(() => window.__airqMap.getZoom());
      await page.screenshot({ path: `${outDir}/${lang}-${view}-${zname}.png` });
    }
    const labels = await page.getByRole("button", { name: lang === "en" ? /cluster near/ : /సమూహం/ }).count();
    check(labels > 0, `${tag}: cluster labels shown (${labels})`);
    // Tap a tier-1 site: Simhadri (coal) at the district zoom.
    // Put the site in the lower part of the map, clear of the boxes at the top on phones.
    await page.evaluate(() => {
      const m = window.__airqMap;
      m.easeTo({ center: [83.09, 17.596], zoom: 10, offset: [0, m.getContainer().clientHeight * 0.18], duration: 0 });
    });
    await page.waitForTimeout(1500);
    const [x, y] = await page.evaluate(() => {
      const p = window.__airqMap.project([83.090, 17.596]);
      const r = window.__airqMap.getContainer().getBoundingClientRect();
      return [r.left + p.x, r.top + p.y];
    });
    await page.mouse.click(x, y);
    await page.waitForTimeout(800);
    const card = page.locator("aside").filter({ hasText: CARD_TEXT[lang] });
    check((await card.count()) === 1, `${tag}: tapping a site opens its card`);
    if (await card.count()) {
      const text = await card.innerText();
      check(/Simhadri/.test(text) && /2,000 MW/.test(text), `${tag}: card shows name and capacity`);
      check(/MoEFCC/.test(text), `${tag}: card cites the pollutant source`);
    }
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    check(overflow <= 0, `${tag}: no sideways scroll (${overflow}px)`);
    await page.screenshot({ path: `${outDir}/${lang}-${view}-card.png` });
    // Renewables: off by default, the switch adds solar parks.
    await page.keyboard.press("Escape");
    check(errors.length === 0, `${tag}: no page errors ${errors.join("; ")}`);
    console.log(`      zooms: ${Object.entries(counts).map(([k, v]) => `${k} ${v.toFixed(1)}`).join(", ")}`);
    await ctx.close();
  }
}
await browser.close();
console.log(failures ? `${failures} FAILED` : "all passed");
process.exitCode = failures ? 1 : 0;
