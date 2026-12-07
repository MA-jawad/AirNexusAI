"""The tools "Ask AP Air" can call (docs/assistant.md). Each one calls our own services, returns
plain data (times already in IST, as the answer should show them) and, where it helps, adds a
card for the website (AQI, forecast, route, best time, news, station). Cards are built here,
from the data, never from the model's text.

Every number the assistant may say must come from one of these results (the chat checks it).
"""

import math
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from backend.services.assistant import texts
from backend.services.cams import CamsUnavailable
from backend.services.forecast import ForecastUnavailable
from backend.services.geocode import GeocodeUnavailable
from backend.services.grid import GridUnavailable
from backend.services.routes import RouteNotFound, RouterUnavailable
from backend.services.trips import TripPointError

CAMS_AFTER_HOURS = (
    3  # station data older than this: the CAMS model stands in (as the website)
)
FAR_KM = 40  # nearest station farther than this: say the air may differ
RECENT_DAYS = 30  # stations silent longer are left out (closed ones)
AMBIGUOUS_KM = 25  # same name this far apart: ask which one
HORIZONS = [6, 12, 24]
MODES = ["car", "two_wheeler", "bus", "walk", "cycle"]
GOOGLE_MODE = {"car": "driving", "two_wheeler": "two-wheeler", "bus": "transit", "cycle": "bicycling",
               "walk": "walking"}  # fmt: skip
HERE = {"", "here", "my location", "near me", "my place", "ఇక్కడ", "నా స్థానం", "నా దగ్గర"}


def km(a_lat: float, a_lon: float, b_lat: float, b_lon: float) -> float:
    r = math.pi / 180
    h = (math.sin((b_lat - a_lat) * r / 2) ** 2
         + math.cos(a_lat * r) * math.cos(b_lat * r) * math.sin((b_lon - a_lon) * r / 2) ** 2)  # fmt: skip
    return 12742 * math.asin(math.sqrt(h))


def _place(name: str) -> dict:
    return {"type": "string", "description": name}


# Tool descriptions for the model (JSON schema, the format Ollama and OpenAI use).
SCHEMAS = [
    {"name": "find_place", "description": "Look up a place in Andhra Pradesh by name (town, village, area, landmark). "
     "Returns its coordinates, or several options when the name is ambiguous (then ask the user which one).",
     "parameters": {"type": "object", "properties": {"name": _place("Place name in English letters, e.g. 'Benz Circle, Vijayawada'")},
                    "required": ["name"]}},
    {"name": "air_now", "description": "Air quality now at a place: CPCB AQI category, AQI and PM2.5 from the nearest "
     "station, or the CAMS model estimate (labelled) while the station feed is old. Also says how old the data is.",
     "parameters": {"type": "object", "properties": {"place": _place("Place name in English letters, or 'my location'")},
                    "required": ["place"]}},
    {"name": "forecast", "description": "PM2.5 forecast for a place 6, 12 and 24 hours ahead (station forecast, or the "
     "CAMS model while the feed is old).",
     "parameters": {"type": "object", "properties": {"place": _place("Place name in English letters, or 'my location'")},
                    "required": ["place"]}},
    {"name": "health_advice", "description": "CPCB's health impact text and simple advice for sensitive groups and for "
     "everyone, for an AQI category. General guidance, not medical advice.",
     "parameters": {"type": "object", "properties": {"category": {"type": "string", "enum": texts.CATEGORY_NAMES}},
                    "required": ["category"]}},
    {"name": "plan_route", "description": "Routes from A to B (optional stops) for a travel mode and departure time: "
     "fastest and cleanest route, minutes, km and PM2.5 breathed; walk/cycle also the quiet-street route.",
     "parameters": {"type": "object", "properties": {
         "origin": _place("Start place name in English letters, or 'my location'"), "destination": _place("Destination place name in English letters"),
         "stops": {"type": "array", "items": {"type": "string"}, "description": "Places to pass on the way (max 5)"},
         "mode": {"type": "string", "enum": MODES, "description": "Default car"},
         "depart": {"type": "string", "description": "'now' (default), a time today/tomorrow as 'HH:MM' (IST), or an ISO time"}},
         "required": ["origin", "destination"]}},
    {"name": "best_time", "description": "Best time to leave in the next 24 hours for a trip A to B (least PM2.5 breathed).",
     "parameters": {"type": "object", "properties": {
         "origin": _place("Start place name in English letters, or 'my location'"), "destination": _place("Destination place name in English letters"),
         "mode": {"type": "string", "enum": MODES}}, "required": ["origin", "destination"]}},
    {"name": "news", "description": "Latest air-pollution news headlines and updates from our data (feed status, "
     "stations, fires, forecasts) for Andhra Pradesh, optionally for one district.",
     "parameters": {"type": "object", "properties": {"district": {"type": "string"},
                                                     "kind": {"type": "string", "enum": ["news", "update"]}}}},
    {"name": "station_info", "description": "Air-quality stations: their status, last reading, latest AQI, and since "
     "when they have data. Give a station or city name, or a place to find the nearest stations.",
     "parameters": {"type": "object", "properties": {"name": _place("Station or city name, or a place")},
                    "required": ["name"]}},
    {"name": "search_knowledge", "description": "Search our knowledge base: air pollution basics and causes, health "
     "and protection (masks, purifiers, indoor air, cooking smoke), WHO and Indian standards, NCAP, GRAP, CPCB "
     "categories, how our map, estimates and forecasts are made, data sources, limits. Cite the document it returns.",
     "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
]  # fmt: skip


class Tools:
    """One conversation's tools: the services, the user's location, and the cards and
    sources collected while answering."""

    def __init__(self, service, cams, forecast, trips, geocode, news, kb, location=None,
                 lang="en", now: Callable[[], datetime] = lambda: datetime.now(UTC), gazetteer=None):  # fmt: skip
        self.service, self.cams, self.forecast_repo, self.trips = (
            service,
            cams,
            forecast,
            trips,
        )
        self.geocode, self.news_service, self.kb = geocode, news, kb
        self.location, self.lang, self.now = location, lang, now
        # AP places with Telugu names (pipeline.gazetteer): a Telugu name becomes the English one.
        self.telugu = {}
        if gazetteer is not None:
            for r in gazetteer.itertuples():
                if isinstance(r.name_te, str) and r.name_te.strip():
                    self.telugu[r.name_te.strip()] = str(r.name)
        self.cards: list[dict] = []
        self.sources: list[str] = []
        self.kb_hits: list[dict] = []  # knowledge-base sections found by search_knowledge
        self.data_notes: list[str] = []
        self.calls: list[dict] = []

    # ------------------------------------------------------------------ dispatch

    def run(self, name: str, args: dict) -> dict:
        self.calls.append({"name": name, "arguments": args})
        fn = getattr(self, f"tool_{name}", None)
        if fn is None:
            return {"error": f"unknown tool {name}"}
        try:
            return fn(**{k: v for k, v in (args or {}).items() if v not in (None, "")})
        except TypeError as exc:
            return {"error": f"bad arguments: {exc}"}
        except (GeocodeUnavailable, RouterUnavailable, GridUnavailable) as exc:
            return {"error": f"service not available right now: {exc}"}

    # ------------------------------------------------------------------ places

    def _stations(self):
        st = self.service.stations().stations
        newest = max(
            (s.last_reading_utc for s in st if s.last_reading_utc), default=None
        )
        recent = [
            s
            for s in st
            if s.last_reading_utc
            and newest - s.last_reading_utc < timedelta(days=RECENT_DAYS)
        ]
        return st, recent

    def english(self, name: str) -> str:
        """Telugu place words -> English names ("విజయవాడలో" -> "Vijayawada"), else unchanged."""
        if not self.telugu:
            return name
        out = []
        for w in name.split():
            core = w.strip(",.?!")
            hit = self.telugu.get(core) or next(
                (
                    en
                    for te, en in self.telugu.items()
                    if len(te) >= 3 and core.startswith(te)
                ),
                None,
            )  # Telugu adds case endings: విజయవాడలో = in Vijayawada
            out.append(hit or w)
        return " ".join(out)

    def tool_find_place(self, name: str) -> dict:
        q = " ".join(name.split())
        if q.casefold() in HERE:
            if self.location:
                return {"status": "ok", "name": self.location.get("label") or "your location",
                        "lat": self.location["lat"], "lon": self.location["lon"]}  # fmt: skip
            return {
                "status": "not_found",
                "message": "No location was shared: ask the user for a place name.",
            }
        q = self.english(q)
        _, recent = self._stations()
        city = [
            s for s in recent if s.city.casefold() == q.casefold().split(",")[0].strip()
        ]
        if city:
            return {"status": "ok", "name": city[0].city, "detail": "city with an air-quality station",
                    "lat": round(sum(s.lat for s in city) / len(city), 5),
                    "lon": round(sum(s.lon for s in city) / len(city), 5)}  # fmt: skip
        places = self.geocode.search(q, limit=6)
        if not places:
            return {
                "status": "not_found",
                "message": f"No place called {q!r} found in or near Andhra Pradesh.",
            }
        first = places[0]
        same = [p for p in places if p.name.casefold() == first.name.casefold()]
        far = [
            p for p in same[1:] if km(p.lat, p.lon, first.lat, first.lon) > AMBIGUOUS_KM
        ]
        # A town or city wins over villages of the same name (Gudivada the town).
        towns = ("city", "town")
        if getattr(first, "kind", None) in towns and not any(
            getattr(p, "kind", None) in towns for p in far
        ):
            far = []
        if far:
            return {"status": "ambiguous", "message": "Several places have this name: ask the user which one.",
                    "options": [f"{p.name} ({p.detail})" for p in [first, *far][:4]]}  # fmt: skip
        return {
            "status": "ok",
            "name": first.name,
            "detail": first.detail,
            "lat": first.lat,
            "lon": first.lon,
        }

    def _where(self, place: str | None) -> dict:
        return self.tool_find_place(place or "")

    def _status(self):
        st = self.service.status(self.now())
        age = st.latest_data_age_hours
        old = age is not None and age > CAMS_AFTER_HOURS
        note = None
        if old and st.latest_data_utc:
            note = (f"The station feed is paused: the newest measurement is from {texts.ist(st.latest_data_utc)} "
                    f"({round(age)} hours ago).")  # fmt: skip
            if note not in self.data_notes:
                self.data_notes.append(note)
        return st, old, note

    # ------------------------------------------------------------------ air now / forecast

    def tool_air_now(self, place: str = "") -> dict:
        loc = self._where(place)
        if loc["status"] != "ok":
            return loc
        _, old, note = self._status()
        st, recent = self._stations()
        pool = (
            recent
            if old
            else [
                s
                for s in st
                if s.aqi_current and s.latest and s.latest.aqi is not None
            ]
        )
        if not pool:
            return {"error": "no station data"}
        s = min(pool, key=lambda x: km(loc["lat"], loc["lon"], x.lat, x.lon))
        d = round(km(loc["lat"], loc["lon"], s.lat, s.lon), 1)
        out = {
            "place": loc["name"],
            "station": f"{s.city} · {s.station}",
            "station_km": d,
        }
        if d > FAR_KM:
            out["far_note"] = (
                f"The nearest station is {d} km away: the air at the place may differ."
            )
        if not old:
            series = self.service.series(s.id, None, 1)
            pm = [v for v in series.values.get("pm25", []) if v is not None]
            out.update({"source": "station measurement", "aqi": s.latest.aqi, "aqi_kind": "CPCB AQI (24-hour)",
                        "category": texts.category_for_aqi(s.latest.aqi),
                        "pm25_last_hour": round(pm[-1], 1) if pm else None,
                        "time": texts.ist(s.latest.until_utc)})  # fmt: skip
        else:
            try:
                c = self.cams.now(self.now())
            except CamsUnavailable:
                c = None
            row = (
                next((x for x in c.stations if x.station_id == s.id), None)
                if c
                else None
            )
            last = (
                {"aqi": s.latest.aqi, "time": texts.ist(s.latest.until_utc)}
                if s.latest and s.latest.aqi
                else None
            )
            if row is None:
                return {
                    **out,
                    "error": "no current data",
                    "data_note": note,
                    "last_measured": last,
                }
            out.update({"source": "CAMS model estimate, not a measurement (corrected to this station's past data)",
                        "pm25_model": row.pm25, "category": texts.category_for_pm25(row.pm25),
                        "category_basis": "PM2.5 sub-index", "time": texts.ist(c.time_utc),
                        "last_measured": last, "data_note": note})  # fmt: skip
        self.cards.append({"type": "aqi", "place": out["place"], "category": out["category"],
                           "aqi": out.get("aqi"), "pm25": out.get("pm25_last_hour", out.get("pm25_model")),
                           "model": old, "source": out["source"], "station": out["station"], "station_km": d,
                           "time": out["time"], "map_link": f"/map?station={s.id}"})  # fmt: skip
        # Small models often stop here; this reminds them (rule 5 of the system prompt).
        out["next_step"] = f"If the user asks about health, exercise or going out: call health_advice with category {out['category']}."
        return out

    def tool_forecast(self, place: str = "") -> dict:
        loc = self._where(place)
        if loc["status"] != "ok":
            return loc
        _, old, note = self._status()
        _, recent = self._stations()
        s = min(recent, key=lambda x: km(loc["lat"], loc["lon"], x.lat, x.lon))
        items = []
        for h in HORIZONS:
            try:
                if old:
                    c = self.cams.now(self.now() + timedelta(hours=h))
                    row = next((x for x in c.stations if x.station_id == s.id), None)
                    if row:
                        items.append({"hours_ahead": h, "time": texts.ist(c.time_utc), "pm25": row.pm25,
                                      "category": texts.category_for_pm25(row.pm25)})  # fmt: skip
                else:
                    f = self.forecast_repo.at(h)
                    row = next((x for x in f.stations if x.station_id == s.id), None)
                    if row:
                        items.append({"hours_ahead": h, "time": texts.ist(f.valid_utc),
                                      "pm25": round(row.pm25_forecast, 1), "category": row.category})  # fmt: skip
            except (CamsUnavailable, ForecastUnavailable):
                continue
        if not items:
            return {
                "place": loc["name"],
                "error": "no forecast available",
                "data_note": note,
            }
        out = {"place": loc["name"], "station": f"{s.city} · {s.station}",
               "source": "CAMS model forecast, not a measurement" if old else "our station forecast (XGBoost)",
               "category_basis": "PM2.5 sub-index", "forecast": items, "data_note": note}  # fmt: skip
        self.cards.append({"type": "forecast", "place": loc["name"], "station": out["station"], "model": old,
                           "source": out["source"], "items": items, "map_link": f"/map?station={s.id}&view=12"})  # fmt: skip
        return out

    def tool_health_advice(self, category: str) -> dict:
        if category not in texts.CATEGORY_NAMES:
            return {"error": f"category must be one of {texts.CATEGORY_NAMES}"}
        self._source(
            "CPCB National AQI (health impact) + our health advice (strings.ts)"
        )
        return texts.health(category, self.lang)

    # ------------------------------------------------------------------ routes

    def _depart(self, depart: str | None) -> datetime | None:
        if not depart or depart.lower() == "now":
            return None
        now = self.now()
        if len(depart) <= 5 and ":" in depart:
            h, m = (int(x) for x in depart.split(":"))
            local = now.astimezone(texts.IST)
            t = local.replace(hour=h, minute=m, second=0, microsecond=0)
            if t < local:
                t += timedelta(days=1)
            return t.astimezone(UTC)
        t = datetime.fromisoformat(depart.replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=texts.IST)

    def _points(self, origin, destination, stops=()):
        places = []
        for p in [origin, *list(stops or [])[:5], destination]:
            loc = self._where(p)
            if loc["status"] != "ok":
                return None, {**loc, "for": p}
            places.append(loc)
        return places, None

    def _trip_link(self, places, mode, depart: datetime | None, pick: str) -> str:
        q = [
            ("route", "1"),
            ("from", f"{places[0]['lat']:.5f},{places[0]['lon']:.5f}"),
            ("fromName", places[0]["name"]),
        ]
        q += [
            ("stop", f"{p['lat']:.5f},{p['lon']:.5f},{p['name']}") for p in places[1:-1]
        ]
        q += [("to", f"{places[-1]['lat']:.5f},{places[-1]['lon']:.5f}"), ("toName", places[-1]["name"]),
              ("mode", mode), ("lambda", "0.5"), ("pick", pick)]  # fmt: skip
        if depart:
            q.append(
                ("depart", depart.astimezone(UTC).isoformat().replace("+00:00", "Z"))
            )
        return "/trip?" + urlencode(q)

    @staticmethod
    def _google(places, route, mode) -> str:
        q = {"api": "1", "origin": f"{places[0]['lat']:.5f},{places[0]['lon']:.5f}",
             "destination": f"{places[-1]['lat']:.5f},{places[-1]['lon']:.5f}", "travelmode": GOOGLE_MODE[mode]}  # fmt: skip
        if mode != "bus" and route.google_waypoints:
            q["waypoints"] = "|".join(f"{la},{lo}" for la, lo in route.google_waypoints)
        return "https://www.google.com/maps/dir/?" + urlencode(q)

    def tool_plan_route(self, origin: str, destination: str, stops=None, mode: str = "car",
                        depart: str | None = None) -> dict:  # fmt: skip
        if mode not in MODES:
            return {"error": f"mode must be one of {MODES}"}
        places, problem = self._points(origin, destination, stops)
        if problem:
            return problem
        try:
            when = self._depart(depart)
            plan = self.trips.plan(
                [(p["lat"], p["lon"]) for p in places], mode, 0.5, when
            )
        except (RouteNotFound, TripPointError, ValueError) as exc:
            return {"error": f"no route: {exc}"}
        _, _, note = self._status()

        def summary(r):
            d = {"minutes": round(r.time_minutes), "km": round(r.distance_km, 1),
                 "pm25_outdoor_mean": round(r.mean_pm25, 1), "pm25_breathed_mean": round(r.breathed_pm25, 1),
                 "exposure": round(r.exposure, 1)}  # fmt: skip
            if plan.street_level:
                d["busy_road_km"] = round(r.busy_km, 2)
            if r.same_as:
                d["same_roads_as"] = r.same_as
            return d

        routes = {"fastest": summary(plan.fastest), "cleanest": summary(plan.cleanest)}
        if plan.quiet is not None:
            routes["quiet_streets"] = summary(plan.quiet)
        f, c = plan.fastest, plan.cleanest
        out = {"from": places[0]["name"], "to": places[-1]["name"], "stops": [p["name"] for p in places[1:-1]],
               "mode": mode, "depart": texts.ist(plan.depart_utc), "routes": routes,
               "cleanest_saves_percent": round(100 * (f.exposure - c.exposure) / f.exposure, 1) if f.exposure else 0.0,
               "cleanest_extra_minutes": round(c.time_minutes - f.time_minutes, 1),
               "pm25_basis": f"estimate of {plan.base_date}" + (" × the typical daily cycle (no forecast for these hours)"
                                                                if plan.typical_cycle else " and the station forecast"),
               "estimate_inputs": (f"stations + satellite (satellite of {plan.satellite_day})"
                                   if getattr(plan, "satellite_day", None) else "stations")
                                  + ("; weather: archived forecast (ERA5 not out yet)"
                                     if getattr(plan, "weather_forecast", False) else ""),
               "data_note": note}  # fmt: skip
        pick = "cleanest" if c.same_as is None else "fastest"
        chosen = c if pick == "cleanest" else f
        self.cards.append({"type": "route", "from": out["from"], "to": out["to"], "stops": out["stops"], "mode": mode,
                           "depart": out["depart"], "routes": routes,
                           "map_link": self._trip_link(places, mode, when, pick),
                           "google_link": self._google(places, chosen, mode)})  # fmt: skip
        return out

    def tool_best_time(self, origin: str, destination: str, mode: str = "car") -> dict:
        if mode not in MODES:
            return {"error": f"mode must be one of {MODES}"}
        places, problem = self._points(origin, destination)
        if problem:
            return problem
        try:
            bt = self.trips.best_times(
                [(p["lat"], p["lon"]) for p in places], mode, 0.5, None
            )
        except (RouteNotFound, TripPointError, ValueError) as exc:
            return {"error": f"no route: {exc}"}
        _, _, note = self._status()
        if not bt.advice_available:  # as on the website: no forecast, no timing advice
            return {"from": places[0]["name"], "to": places[-1]["name"], "mode": mode, "no_timing_advice": True,
                    "message": "No forecast covers this trip now, so we give no best time to leave. Do not suggest a departure time.",
                    "data_note": note}  # fmt: skip
        best = next(b for b in bt.best if b.kind == "fastest")
        worst = max(bt.options, key=lambda o: o.fastest)
        out = {"from": places[0]["name"], "to": places[-1]["name"], "mode": mode,
               "best_departure": texts.ist(best.depart_utc), "less_than_leaving_now_percent": best.saving_pct,
               "worst_departure": texts.ist(worst.depart_utc),
               "less_than_worst_percent": round(100 * (worst.fastest - best.exposure) / worst.fastest, 1) if worst.fastest else 0.0,
               "basis": "station forecast",
               "data_note": note}  # fmt: skip
        # As on the website: up to 2 times >= 5 % cleaner than now, 3 h apart; none: leaving now is fine.
        top = [b for b in getattr(bt, "top", []) if b.kind == "fastest"]
        out["good_departures"] = [{"time": texts.ist(b.depart_utc), "less_than_leaving_now_percent": b.saving_pct}
                                  for b in top]  # fmt: skip
        out["leaving_now_is_fine"] = not top
        self.cards.append({"type": "best_time", "from": out["from"], "to": out["to"], "mode": mode,
                           "best_departure": out["best_departure"], "saving_percent": best.saving_pct,
                           "map_link": self._trip_link(places, mode, best.depart_utc, "fastest")})  # fmt: skip
        return out

    # ------------------------------------------------------------------ news / stations / knowledge

    def tool_news(self, district: str | None = None, kind: str | None = None) -> dict:
        items = self.news_service.items(
            kind if kind in ("news", "update") else None, district, self.now()
        ).items[:5]
        rows = [{"type": i.type, "title": i.title, "detail": i.detail, "time": texts.ist(i.time_utc), "source": i.source,
                 "district": i.district, "link": i.link} for i in items]  # fmt: skip
        if rows:
            self.cards.append({"type": "news", "items": rows, "map_link": "/news"})
        return (
            {"items": rows, "count": len(rows)}
            if rows
            else {"items": [], "message": "No items."}
        )

    def tool_station_info(self, name: str) -> dict:
        st, _ = self._stations()
        q = self.english(name).casefold().strip()
        hits = [
            s for s in st if q and (q in s.city.casefold() or q in s.station.casefold())
        ]
        if not hits:
            loc = self.tool_find_place(name)
            if loc["status"] != "ok":
                return loc
            hits = sorted(st, key=lambda s: km(loc["lat"], loc["lon"], s.lat, s.lon))[
                :3
            ]
        self._status()
        rows = []
        for s in hits[:6]:
            rows.append({"station": f"{s.city} · {s.station}", "id": s.id, "status": s.status,
                         "latest_aqi": s.latest.aqi if s.latest else None,
                         "latest_aqi_time": texts.ist(s.latest.until_utc) if s.latest else None,
                         "last_reading": texts.ist(s.last_reading_utc) if s.last_reading_utc else None,
                         "data_since": texts.ist(s.first_hour_utc) if s.first_hour_utc else None})  # fmt: skip
        self.cards.append(
            {
                "type": "stations",
                "items": rows,
                "map_link": f"/map?station={rows[0]['id']}",
            }
        )
        return {
            "stations": rows,
            "status_meaning": "active = reported in the newest hour; stale = behind",
        }

    def _source(self, s: str) -> None:
        if s not in self.sources:
            self.sources.append(s)

    def tool_search_knowledge(self, query: str) -> dict:
        hits = self.kb.search(query, k=4)
        self.kb_hits += hits
        for h in hits:
            self._source(h["doc"])
        return {
            "results": [
                {"document": h["doc"], "section": h["title"], "text": h["text"]}
                for h in hits
            ]
        }
