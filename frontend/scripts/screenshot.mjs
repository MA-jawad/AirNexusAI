// Phone/desktop check of the running site: screenshots plus a small audit per screen size
// (sideways scrolling, touch targets under 44 px, browser errors).
// Usage (with the site running): npm run screenshot [-- <url> <outDir>]
// e.g.  npm run screenshot -- "http://127.0.0.1:5180/?station=5628"
// Chromium lives in <project>/.cache/ms-playwright (install: npm run browsers).
import { mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
process.env.PLAYWRIGHT_BROWSERS_PATH ??= resolve(root, ".cache/ms-playwright");
const { chromium } = await import("playwright");

const url = process.argv[2] ?? "http://127.0.0.1:5180/";
const outDir = resolve(process.argv[3] ?? resolve(root, ".cache/screenshots"));
mkdirSync(outDir, { recursive: true });

const phone = { deviceScaleFactor: 2, isMobile: true, hasTouch: true };
const views = {
  "phone-360": { viewport: { width: 360, height: 740 }, ...phone },
  "phone-390": { viewport: { width: 390, height: 844 }, ...phone },
  "phone-414": { viewport: { width: 414, height: 896 }, ...phone },
  "phone-landscape": { viewport: { width: 844, height: 390 }, ...phone },
  desktop: { viewport: { width: 1280, height: 800 } },
};

// Runs in the page: what a finger can't hit comfortably, and whether the page scrolls sideways.
function audit() {
  const small = [];
  for (const el of document.querySelectorAll("button, a[href], input, select, [role=button]")) {
    const r = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    if (r.width === 0 || r.height === 0 || style.visibility === "hidden") continue;
    if (el.closest(".maplibregl-ctrl")) continue; // MapLibre's own controls
    if (Math.min(r.width, r.height) < 44) {
      const name = el.getAttribute("aria-label") || el.textContent?.trim() || el.getAttribute("type") || el.tagName;
      small.push(`${name.slice(0, 24)} ${Math.round(r.width)}x${Math.round(r.height)}`);
    }
  }
  const overflow = document.documentElement.scrollWidth - window.innerWidth;
  return { small, overflow };
}

// Software WebGL, so maps render without a GPU.
const browser = await chromium.launch({
  args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"],
});
let problems = 0;
for (const [name, options] of Object.entries(views)) {
  const page = await browser.newPage(options);
  page.on("console", (m) => {
    if (m.type() === "error") {
      problems++;
      console.log(`[${name}] console error: ${m.text()}`);
    }
  });
  page.on("pageerror", (e) => {
    problems++;
    console.log(`[${name}] page error: ${e.message}`);
  });
  await page.goto(url, { waitUntil: "networkidle" });
  await page.waitForTimeout(1500);
  const file = resolve(outDir, `${name}.png`);
  await page.screenshot({ path: file });
  const { small, overflow } = await page.evaluate(audit);
  if (overflow > 0) problems++;
  console.log(`${name}: ${file}`);
  console.log(`  sideways scroll: ${overflow > 0 ? `YES (${overflow}px)` : "no"}`);
  console.log(`  targets < 44px: ${small.length ? small.join(", ") : "none"}`);
  await page.close();
}
await browser.close();
process.exitCode = problems ? 1 : 0;
