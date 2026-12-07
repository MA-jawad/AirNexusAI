// Renders the PNG app icons from public/icons/*.svg (run after changing an SVG):
//   npm run icons
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
process.env.PLAYWRIGHT_BROWSERS_PATH ??= resolve(root, ".cache/ms-playwright");
const { chromium } = await import("playwright");

const icons = resolve(root, "frontend/public/icons");
const jobs = [
  ["icon.svg", "icon-192.png", 192],
  ["icon.svg", "icon-512.png", 512],
  ["icon-maskable.svg", "icon-maskable-512.png", 512],
  ["icon-maskable.svg", "apple-touch-icon.png", 180], // iOS rounds the corners itself
];

const browser = await chromium.launch();
for (const [svg, png, size] of jobs) {
  const page = await browser.newPage({ viewport: { width: size, height: size } });
  const data = readFileSync(resolve(icons, svg)).toString("base64");
  await page.setContent(
    `<body style="margin:0"><img src="data:image/svg+xml;base64,${data}" width="${size}" height="${size}"></body>`,
  );
  await page.screenshot({ path: resolve(icons, png), omitBackground: true });
  console.log(`${png} (${size}px)`);
  await page.close();
}
await browser.close();
