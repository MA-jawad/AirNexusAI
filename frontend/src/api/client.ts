import { reportResponse } from "./savedData";
import type {
  AqiAt,
  AqiFrames,
  BestTimes,
  CamsSet,
  ChatMessage,
  ChatReply,
  NewsSet,
  Completeness,
  FireCollection,
  ForecastSet,
  Outliers,
  Place,
  SatelliteCollection,
  SatelliteProduct,
  Trend,
  WindField,
  GridCells,
  GridDays,
  Heatmap,
  IndustrySet,
  CitySurfaceSet,
  Series,
  StationList,
  Status,
  TripPlan,
  TripRequest,
} from "./types";

type Params = Record<string, string | number | undefined>;

async function get<T>(path: string, params: Params = {}): Promise<T> {
  const url = new URL(`/api/v1${path}`, window.location.origin);
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined) url.searchParams.set(key, String(value));
  }
  const res = await fetch(url);
  if (!res.ok) throw new Error(`${res.status} ${res.statusText} (${path})`);
  // Set by the service worker when it answered from its saved copy (public/sw.js).
  reportResponse(path, res.headers.get("X-Airq-From-Cache"));
  return (await res.json()) as T;
}

/** An API error with the server's message (and, for a trip, the point it is about). */
export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly point: number | null = null) {
    super(message);
  }
}

/** POST that reads the server's error detail ({message, point} or a string). */
async function post<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  const res = await fetch(`/api/v1${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!res.ok) {
    let message = `${res.status} ${res.statusText}`;
    let point: number | null = null;
    try {
      const detail = (await res.json()).detail;
      if (typeof detail === "string") message = detail;
      else if (detail?.message) {
        message = detail.message;
        point = typeof detail.point === "number" ? detail.point : null;
      } else if (Array.isArray(detail)) message = "invalid request";
    } catch {
      // not JSON: keep the status text
    }
    throw new ApiError(message, res.status, point);
  }
  return (await res.json()) as T;
}

export const api = {
  status: () => get<Status>("/status"),
  cams: () => get<CamsSet>("/cams"),
  news: (opts: { type?: "news" | "update"; district?: string } = {}) => get<NewsSet>("/news", opts),
  stations: () => get<StationList>("/stations"),
  series: (id: number, opts: { end?: string; days?: number } = {}) =>
    get<Series>(`/stations/${id}/series`, opts),
  aqiAt: (time: string) => get<AqiAt>("/aqi", { time }),
  frames: (opts: { end?: string; days?: number } = {}) => get<AqiFrames>("/aqi/frames", opts),
  gridCells: () => get<GridCells>("/grid/cells"),
  grid: (opts: { end?: string; days?: number } = {}) => get<GridDays>("/grid/pm25", opts),
  heatmap: (date?: string) => get<Heatmap>("/grid/heatmap", { date }),
  heatmapForecast: (horizon: number) => get<Heatmap>("/grid/heatmap/forecast", { horizon }),
  planTrip: (req: TripRequest, signal?: AbortSignal) => post<TripPlan>("/routes/plan", req, signal),
  assistant: (req: { messages: ChatMessage[]; lang: "en" | "te"; location?: { lat: number; lon: number; label?: string } }, signal?: AbortSignal) =>
    post<ChatReply>("/assistant/chat", req, signal),
  bestTime: (req: TripRequest) => post<BestTimes>("/routes/best-time", req),
  searchPlaces: (q: string, bias?: { lat: number; lon: number; zoom: number }) =>
    get<Place[]>("/geocode/search", { q, limit: 6, ...(bias ?? {}) }),
  placeAt: (lat: number, lon: number) => get<Place | null>("/geocode/reverse", { lat, lon }),
  forecast: (horizon: number) => get<ForecastSet>("/forecast", { horizon }),
  industries: (date?: string) => get<IndustrySet>("/industries", { date }),
  citySurface: (date?: string) => get<CitySurfaceSet>("/city-surface", { date }),
  fires: (date?: string) => get<FireCollection>("/fires", { date }),
  satellite: (product: SatelliteProduct, date?: string) => get<SatelliteCollection>("/satellite", { product, date }),
  wind: (opts: { date?: string; time?: string; horizon?: number }) => get<WindField>("/grid/wind", opts),
  trend: (by: Trend["by"], freq: Trend["freq"]) => get<Trend>("/explore/trend", { by, freq }),
  completeness: (opts: { start?: string; end?: string } = {}) => get<Completeness>("/explore/completeness", opts),
  outliers: (parameter: string) => get<Outliers>("/explore/outliers", { parameter }),
};
