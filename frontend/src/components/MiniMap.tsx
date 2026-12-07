import { COORDINATE_SYSTEM } from "@deck.gl/core";
import { BitmapLayer, ScatterplotLayer } from "@deck.gl/layers";
import * as maplibregl from "maplibre-gl";
import { Map as MapLibre } from "react-map-gl/maplibre";
import type { Station } from "../api/types";
import { categoryOf, NO_DATA, rgb } from "../lib/aqi";
import { AP_BOUNDS, BASEMAP_STYLE } from "../lib/basemap";
import type { Surface } from "../lib/heatmap";
import { DeckOverlay } from "./MapView";

// A still preview of the map (no panning or zooming): the newest PM2.5 surface and the
// stations' latest AQI. The home page wraps it in a link to the full map.
export default function MiniMap({ stations, surface }: { stations: Station[]; surface: Surface | null }) {
  const layers = [
    new BitmapLayer({
      id: "pm25-surface",
      image: surface?.canvas ?? null,
      bounds: surface ? [surface.heatmap.west, surface.heatmap.south, surface.heatmap.east, surface.heatmap.north] : [0, 0, 0, 0],
      visible: surface != null,
      _imageCoordinateSystem: COORDINATE_SYSTEM.LNGLAT,
      textureParameters: { minFilter: "linear", magFilter: "linear" },
    }),
    new ScatterplotLayer<Station>({
      id: "stations",
      data: stations,
      getPosition: (s) => [s.lon, s.lat],
      getFillColor: (s) =>
        rgb(s.aqi_current && s.latest?.aqi != null ? categoryOf(s.latest.aqi).color : NO_DATA.color),
      getLineColor: [17, 24, 39],
      radiusUnits: "pixels",
      getRadius: 5,
      stroked: true,
      lineWidthUnits: "pixels",
      getLineWidth: 1,
    }),
  ];
  return (
    <MapLibre
      mapLib={maplibregl}
      initialViewState={{ bounds: AP_BOUNDS, fitBoundsOptions: { padding: 8 } }}
      mapStyle={BASEMAP_STYLE}
      style={{ width: "100%", height: "100%" }}
      interactive={false}
      attributionControl={false}
    >
      <DeckOverlay layers={layers} />
      {/* A still map cannot open MapLibre's attribution button: credit in one line. */}
      <span className="pointer-events-none absolute bottom-1 right-1.5 rounded bg-white/85 px-1 text-[10px] text-neutral-600">
        © OpenStreetMap contributors · OpenFreeMap · OpenMapTiles
      </span>
    </MapLibre>
  );
}
