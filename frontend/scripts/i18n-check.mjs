// English / Telugu check of the website on a 360 px phone and a desktop, with screenshots.
// Needs the site and the API running. Usage: npm run i18n-check [-- <base url> <outDir>]
import { mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
process.env.PLAYWRIGHT_BROWSERS_PATH ??= resolve(root, ".cache/ms-playwright");
const { chromium } = await import("playwright");
const base = process.argv[2] ?? "http://127.0.0.1:5181";
const outDir = resolve(process.argv[3] ?? resolve(root, ".cache/screenshots/i18n"));
mkdirSync(outDir, { recursive: true });

const PAGES = {
  home: "/",
  map: "/map",
  station: "/map?station=5628",
  routes: "/map?route=1&from=3409493&to=5628&mode=two_wheeler&lambda=0.5",
  news: "/news",
  trip: "/trip",
  explore: "/explore",
  forecast: "/explore/forecast",
  industries: "/explore/industries",
};
const VIEWS = {
  phone: { viewport: { width: 360, height: 740 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true },
  desktop: { viewport: { width: 1280, height: 800 } },
};
let failures = 0;
const check = (ok, what) => {
  if (!ok) console.log(`FAIL  ${what}`);
  failures += ok ? 0 : 1;
};

const browser = await chromium.launch({ args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] });
for (const lang of ["en", "te"]) {
  for (const [view, opts] of Object.entries(VIEWS)) {
    const ctx = await browser.newContext({ ...opts, serviceWorkers: "block" });
    await ctx.addInitScript((l) => localStorage.setItem("airq.lang", l), lang);
    for (const [name, path] of Object.entries(PAGES)) {
      const page = await ctx.newPage();
      const errors = [];
      page.on("pageerror", (e) => errors.push(e.message));
      await page.goto(base + path, { waitUntil: "networkidle" });
      await page.waitForTimeout(name === "routes" ? 4000 : 1500);
      const r = await page.evaluate(() => {
        const nav = [...document.querySelectorAll('nav[aria-label="Main"] a, nav[aria-label="Main"] button')]
          .filter((el) => el.getBoundingClientRect().width > 0);
        const clipped = nav.filter((el) => el.getBoundingClientRect().right > innerWidth + 1).map((el) => el.textContent);
        const text = document.body.innerText;
        return {
          overflow: document.documentElement.scrollWidth - innerWidth,
          clipped,
          placeholders: (text.match(/\{[a-z]+\}/g) ?? []).slice(0, 3),
          telugu: /[ఀ-౿]/.test(text),
          lang: document.documentElement.lang,
        };
      });
      const tag = `${lang} ${view} ${name}`;
      check(r.overflow <= 0, `${tag}: sideways scroll ${r.overflow}px`);
      check(r.clipped.length === 0, `${tag}: top bar items cut off: ${r.clipped.join(", ")}`);
      check(r.placeholders.length === 0, `${tag}: unfilled ${r.placeholders.join(" ")}`);
      check(lang === "en" || (r.telugu && r.lang === "te"), `${tag}: Telugu shown (lang=${r.lang})`);
      check(errors.length === 0, `${tag}: page errors ${errors.join("; ")}`);
      await page.screenshot({ path: `${outDir}/${lang}-${view}-${name}.png` });
      await page.close();
    }
    await ctx.close();
  }
}
// The switch itself: English -> తెలుగు, remembered after a reload.
{
  const ctx = await browser.newContext({ ...VIEWS.desktop, serviceWorkers: "block" });
  const page = await ctx.newPage();
  await page.goto(`${base}/`, { waitUntil: "networkidle" });
  await page.getByRole("button", { name: /తెలుగులో చూపించు/ }).click();
  await page.waitForTimeout(500);
  const after = await page.locator('nav[aria-label="Main"]').innerText();
  await page.reload({ waitUntil: "networkidle" });
  const reloaded = await page.locator('nav[aria-label="Main"]').innerText();
  check(after.includes("మ్యాప్") && reloaded.includes("మ్యాప్"), "switch: Telugu after the click and after a reload");
  await ctx.close();
}
await browser.close();
console.log(failures ? `${failures} FAILED` : "all passed");
process.exitCode = failures ? 1 : 0;
