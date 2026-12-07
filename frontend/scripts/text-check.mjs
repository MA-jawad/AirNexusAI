// "Less text" check (docs/ux_v2.md): on every page, English and Telugu, 360 px phone and
// desktop, no visible paragraph longer than LIMIT characters outside an ⓘ popup. Exempt:
// the Privacy & Terms page (a legal text) and news headlines (they are other sites' words).
// Also opens a planned trip (all details on phones) and a station panel. Prints each long
// paragraph found. Usage: npm run text-check [-- <base url> [--report]]
//   --report: list everything, never fail (to see how much text there is)
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
process.env.PLAYWRIGHT_BROWSERS_PATH ??= resolve(root, ".cache/ms-playwright");
const { chromium } = await import("playwright");
const base = process.argv[2]?.startsWith("http") ? process.argv[2] : "http://127.0.0.1:5181";
const report = process.argv.includes("--report");
const LIMIT = Number(process.argv.find((a) => a.startsWith("--limit="))?.slice(8) ?? 140);

const PAGES = [
  "/", "/map", "/map?station=5628", "/trip?from=3409493&to=5628&mode=two_wheeler", "/news", "/explore",
  "/explore/forecast", "/explore/data", "/explore/industries", "/explore/about", "/explore/visualization",
];
const VIEWS = {
  phone: { viewport: { width: 360, height: 740 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true },
  desktop: { viewport: { width: 1280, height: 800 } },
};

let failures = 0;
const browser = await chromium.launch({ args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] });
for (const lang of ["en", "te"]) {
  for (const [view, opts] of Object.entries(VIEWS)) {
    const ctx = await browser.newContext({ ...opts, serviceWorkers: "block" });
    await ctx.addInitScript((l) => localStorage.setItem("airq.lang", l), lang);
    const page = await ctx.newPage();
    for (const path of PAGES) {
      await page.goto(base + path, { waitUntil: "networkidle" });
      await page.waitForTimeout(1500);
      if (path.startsWith("/trip")) {
        // Wait for the routes, then open everything a phone can show.
        await page.locator('section[aria-label] [aria-pressed]').first().waitFor({ timeout: 20000 }).catch(() => {});
        const more = page.getByRole("button", { name: /^(More|మరిన్ని)/ });
        if (view === "phone" && (await more.count())) await more.first().click().catch(() => {});
        await page.waitForTimeout(800);
      }
      const long = await page.evaluate((limit) => {
        const shown = (el) => {
          const r = el.getBoundingClientRect();
          const s = getComputedStyle(el);
          return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none";
        };
        return [...document.querySelectorAll("p, li, dd, label, figcaption")]
          .filter((el) => !el.closest("[data-info-popup], [data-exempt-text]"))
          .filter((el) => !el.querySelector("p, li, dd, select, input, textarea"))
          .filter(shown)
          .map((el) => el.innerText.replace(/\s+/g, " ").trim())
          .filter((t) => t.length > limit);
      }, LIMIT);
      for (const t of long) console.log(`LONG  ${lang} ${view} ${path}: (${t.length}) ${t.slice(0, 110)}…`);
      if (long.length && !report) failures += long.length;
      if (!long.length) console.log(`PASS  ${lang} ${view} ${path}: no paragraph over ${LIMIT} characters`);
    }
    await ctx.close();
  }
}
await browser.close();
console.log(failures ? `${failures} FAILED` : "all passed");
process.exitCode = failures ? 1 : 0;
