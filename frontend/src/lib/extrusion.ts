// 3D view of the PM2.5 surface: one column per 0.05° cell (every 2nd pixel of the 0.025°
// raster), height and colour from PM2.5. Loaded only when the 3D view is switched on
// (dynamic import from the Visualization page).
import { ColumnLayer } from "@deck.gl/layers";
import { rampColor, type Surface } from "./heatmap";

export const METRES_PER_UG = 300; // column height: 1 µg/m³ = 300 m (100 µg/m³ = 30 km)
const STRIDE = 2;

interface Cell {
  position: [number, number];
  pm25: number;
}

const cache = new WeakMap<Surface, Cell[]>();

export function cellsOf(s: Surface): Cell[] {
  const hit = cache.get(s);
  if (hit) return hit;
  const { width, height, west, north, east, south } = s.heatmap;
  const dx = (east - west) / width;
  const dy = (north - south) / height;
  const out: Cell[] = [];
  for (let y = 0; y < height; y += STRIDE) {
    for (let x = 0; x < width; x += STRIDE) {
      const v = s.pm25[y * width + x];
      if (v) out.push({ position: [west + (x + STRIDE / 2) * dx, north - (y + STRIDE / 2) * dy], pm25: v - 1 });
    }
  }
  cache.set(s, out);
  return out;
}

export function extrusionLayer(s: Surface, wireframe: boolean) {
  const cellMetres = 0.05 * 110_574; // ~5.5 km (north-south size of a 0.05° cell)
  // Square columns: a 4-sided ColumnLayer turned 45° (GridCellLayer has no wireframe).
  return new ColumnLayer<Cell>({
    id: wireframe ? "pm25-3d-wire" : "pm25-3d", // a new layer: deck.gl builds the geometry once
    data: cellsOf(s),
    getPosition: (c) => c.position,
    diskResolution: 4,
    angle: 45,
    radius: (cellMetres * 0.92) / Math.SQRT2,
    extruded: true,
    // Wireframe: the columns' edges only, coloured by PM2.5 (the grid structure).
    wireframe,
    filled: !wireframe,
    lineWidthUnits: "pixels",
    getLineWidth: 1,
    getElevation: (c) => c.pm25,
    elevationScale: METRES_PER_UG,
    getFillColor: (c) => [...rampColor(c.pm25), 235],
    getLineColor: (c) => [...rampColor(c.pm25), 255],
    material: { ambient: 0.55, diffuse: 0.55, shininess: 16 },
    pickable: true,
    updateTriggers: { getFillColor: s.heatmap.date, getLineColor: s.heatmap.date },
  });
}
