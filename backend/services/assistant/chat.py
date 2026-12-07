"""The "Ask AP Air" conversation (docs/assistant.md): system prompt, the tool loop, and the
checks after the model answers.

1. The model gets the rules (only air quality and this website; numbers only from tools;
   health = general guidance, not medical advice; say when data is old; ask back on
   ambiguous places; answer in English) and the tools. English only for now (decided
   18 Oct 2026): a question in Telugu gets an English answer with one line saying so.
2. Up to MAX_ROUNDS rounds of tool calls (our own services, tools.py).
3. Number check: every number in the answer must appear in a tool result, the knowledge base
   text it was given, the user's own words or today's date. If not, the model is asked once
   to rewrite; numbers still unchecked are replaced by "…" and the reply says so.
4. If health advice was used, the "general guidance, not medical advice" line is added when
   the model left it out; the data-age note goes with the reply.

Stateless: the client sends the conversation each time, so the website, Telegram and
WhatsApp can share it.
"""

import json
import re
import time
from datetime import UTC, datetime

from backend.services.assistant import texts
from backend.services.assistant.tools import SCHEMAS, Tools

TOOL_NAMES = {t["name"] for t in SCHEMAS}

MAX_ROUNDS = 5
MAX_HISTORY = 12  # messages kept from the conversation
MAX_TOOL_CHARS = 6000
LANG = "en"  # the assistant answers in English only (docs/assistant.md)

SYSTEM = """You are "Ask AP Air", the assistant of the AP Air Quality website (Andhra Pradesh, India).

Rules:
1. Topics: everything about air quality and air pollution: what causes it, what PM2.5, PM10 and the AQI mean,
   health and protection (masks, air purifiers, indoor air, cooking smoke, children, older people, asthma,
   pregnancy), weather and seasons, crackers, crop burning, traffic, industries, standards and government
   programmes (WHO, India's standards, NCAP, GRAP), the air in Andhra Pradesh now and in the forecast, healthier
   routes and when to leave, and our data, map and methods. Greetings, thanks, "who are you", "what can you
   do": answer warmly in one or two sentences and suggest a question you can answer. Only for requests clearly
   unrelated to air (sports scores, homework, films, politics, recipes, coding) say politely in one sentence
   that you can only help with air quality, and give one example question.
2. Numbers: every number you write (AQI, PM2.5, µg/m³, minutes, km, percent, times, dates, counts, deaths)
   must come from a tool result in this conversation or from a knowledge-base text below or from
   search_knowledge, and then you cite that document as [document name]. Never write a number from memory;
   if no source gives it, answer without the number.
3. Tools for data: air_now for the air now; forecast for the coming hours; plan_route for routes (default mode
   car, depart now); best_time for when to leave; news for news; station_info for stations. General questions
   (what, why, how, should I): answer from the knowledge-base texts below; if they do not cover the question,
   call search_knowledge. Do not call data tools for general questions.
4. Give place names to the tools in English letters (e.g. "Rajamahendravaram", not "రాజమహేంద్రవరం"). If a
   tool says a place is ambiguous, ask the user which one (list the options). If a place is not found, ask
   for another name. If the user asks about the air "here" or "near me" without a shared location, ask which
   city.
5. Health: for the air now at a place (jogging, children playing outside today) get air_now, then
   health_advice for its category. General health questions: answer from the knowledge base. End every health
   answer with: "{disclaimer}" When someone has symptoms (breathlessness, chest pain, wheezing, a cough that
   does not go away), tell them to see a doctor.
6. If a tool result has a data_note (old station data) or says "model estimate", say so plainly in one short
   sentence.
7. Style: English, simple words, 3 to 6 short lines. Give practical tips (a few short "- " points are fine).
   No tables, no URLs, no headings. Cite the documents you used as [document name]; do not write a "Source"
   line yourself (it is added for you). Answer in English also when the user writes in Telugu or another
   language. Keep place and station names as they are.

Now: {now}. The user's location: {location}.

Knowledge base texts for this question (use them if relevant; cite as [document name]):
{excerpts}"""

# Data intent: a question about the air at a place or time, a route, a station or the news goes
# to the data model; everything else (general questions, small talk) to the general model.
DATA_WORDS = re.compile(
    r"\b(now|today|tonight|tomorrow|this (morning|evening|afternoon|week)|right now|current(ly)?|at the moment|"
    r"forecast|route|routes|from \w+.* to \w+|leave|leaving|depart|best time to (leave|go|travel)|station|stations|"
    r"news|near me|my location|here)\b",
    re.IGNORECASE,
)
# "the air in Rajupalem": a named place (capitalised), not "in India" or "in Indian cities".
AIR_IN_PLACE = re.compile(r"\b(?:[Aa]ir|AQI|[Pp]ollution)(?: quality)? (?:in|at|of) (?!India\b|Indian\b)[A-Z][a-z]")
# Health or activity intent: the answer needs the CPCB advice (health_advice).
HEALTH_WORDS = re.compile(
    r"\b(safe|jog|jogging|run|running|walk|walking|exercise|workout|gym|sport|sports|play|playing|outside|"
    r"outdoors?|cycle|cycling|asthma|asthmatic|breath\w*|cough\w*|health|healthy|child|children|kids?|"
    r"elderly|old people|pregnan\w*|heart|lungs?|mask)\b",
    re.IGNORECASE,
)
NUDGE = ("Check: this question is about specific places, times, routes, stations or news. Call the matching "
         "tool (air_now, forecast, plan_route, best_time, station_info or news) and answer from its result; "
         "numbers from the knowledge base are not about this trip or place.")  # fmt: skip
# Where each tool's facts come from (the source line of an answer that used it).
TOOL_SOURCES = {
    "air_now": "CPCB/APPCB stations (our map)", "forecast": "our station forecast (CPCB/APPCB data, weather forecast)",
    "station_info": "CPCB/APPCB stations (our map)", "health_advice": "CPCB, National Air Quality Index (2014)",
    "plan_route": "our route planner (OpenStreetMap roads, our PM2.5 estimate)",
    "best_time": "our route planner (OpenStreetMap roads, our PM2.5 estimate)",
    "news": "news headlines (The Hindu, The Hans India, Sakshi, GDELT)",
}  # fmt: skip


# Andhra Pradesh cities and district towns (lower case): a question naming one is about data.
AP_PLACES = frozenset(["visakhapatnam", "vizag", "vijayawada", "guntur", "nellore", "kurnool", "tirupati", "tirumala", "kakinada", "rajahmundry", "rajamahendravaram", "eluru", "ongole", "anantapur", "anantapuram", "kadapa", "chittoor", "srikakulam", "vizianagaram", "machilipatnam", "amaravati", "bhimavaram", "tenali", "nandyal", "hindupur", "adoni", "proddatur", "madanapalle", "chilakaluripet", "narasaraopet", "tadepalligudem", "gudivada", "kavali", "markapur", "puttaparthi", "rayachoti", "bapatla", "paderu", "anakapalli", "amalapuram", "parvathipuram", "srikalahasti", "dharmavaram", "tadipatri", "guntakal"])


def is_data_question(text: str, places: frozenset = frozenset()) -> bool:
    """True for questions about the air at a place or time, routes, stations or news."""
    if DATA_WORDS.search(text) or AIR_IN_PLACE.search(text):
        return True
    words = {w.casefold() for w in re.findall(r"[A-Za-z]+", text)}
    return bool(words & places)


NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)*(?![\w])")
# Names with digits that are not data: pollutant and product names.
NAMES = re.compile(r"PM\s?2[.,]5|PM\s?10|NO₂|NO2|SO₂|SO2|O₃|O3|CO₂|CO2|Sentinel-5P|S5P|ERA5|bge-m3|H3|N95|N99|XGBoost",
                   re.IGNORECASE)  # fmt: skip
# [document] citations in an answer. Only the answer is masked: tool results are JSON, whose
# lists are in brackets too (masking them hid every number in a list, found 27 Oct 2026).
CITATION = re.compile(r"\[[^\]\n]{1,80}\]")
SMALL_OK = 10  # small integers (steps, "2 routes") are not checked


def numbers(text: str) -> list[float]:
    out = []
    for m in NUMBER.finditer(NAMES.sub(" ", text)):
        s = m.group(0)
        s = (
            s.replace(",", "")
            if re.fullmatch(r"\d{1,3}(,\d{3})+", s)
            else s.replace(",", ".")
        )
        try:
            out.append(float(s))
        except ValueError:
            continue
    return out


def grounded(n: float, known: set[float]) -> bool:
    if n <= SMALL_OK and n == int(n):
        return True
    return any(
        n == k or n == round(k) or n == round(k, 1) or n == int(k) for k in known
    )


def ungrounded(answer: str, sources: list[str]) -> list[str]:
    known = {x for s in sources for x in numbers(s)}
    bad = []
    masked = CITATION.sub(lambda x: " " * len(x.group(0)), answer)
    for m in NUMBER.finditer(NAMES.sub(lambda x: " " * len(x.group(0)), masked)):
        vals = numbers(m.group(0))
        if vals and not grounded(vals[0], known):
            bad.append(m.group(0))
    return bad


STOP = frozenset("""about above after again also always because been before being both could does doing down
during each from further have having here into itself just like many more most much must only other over
same should some such than that their them then there these they this those through under until very what
when where which while will with your yours you're it's don't can't isn't""".split())  # noqa: SIM905
USED_SHARE = 0.3  # share of an answer's content words found in a section for it to count as used
STRONG_SHARE = 0.45  # for a second section, or when data tools answered the question
MIN_WORDS = 12  # an answer needs this many content words to be matched to a section by overlap


def content_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z'-]{3,}", text.casefold()) if w not in STOP}


def used_hits(answer: str, hits: list[dict], max_hits: int = 2, data: bool = False) -> list[dict]:
    """The knowledge-base sections an answer drew on: those it cites as [document], else the
    ones sharing most of its content words (small models often leave the citation out): the
    best at USED_SHARE, a second (or any, when `data` tools answered) at STRONG_SHARE."""
    words = content_words(CITATION.sub(" ", answer))
    by_number = number_hits(answer, hits)

    def share(h: dict) -> float:
        return len(words & content_words(h["title"] + " " + body(h))) / len(words) if words else 0.0

    # A citation names a document; of its sections, those the answer takes numbers from, else
    # the one sharing most of its words.
    cited: list[dict] = []
    for doc in dict.fromkeys(h["doc"] for h in hits if f"[{h['doc']}]" in answer):
        of_doc = [h for h in hits if h["doc"] == doc]
        cited += [h for h in of_doc if h in by_number] or [max(of_doc, key=share)]
    # A section an answer takes a number from is a source too (the number check passed on it).
    cited += [h for h in by_number if h not in cited]
    if len(words) < MIN_WORDS:  # a greeting or a refusal: too little to match on
        return cited
    scored = sorted(((len(words & content_words(h["title"] + " " + body(h))) / len(words), i)
                     for i, h in enumerate(hits)), reverse=True)  # fmt: skip
    near = [hits[i] for rank, (share, i) in enumerate(scored[:max_hits])
            if share >= (STRONG_SHARE if rank or data else USED_SHARE)]  # fmt: skip
    out = cited + [h for h in near if h not in cited]
    return list({id(h): h for h in out}.values())


def answer_numbers(answer: str) -> set[float]:
    """The answer's numbers that point to a source (not small counts, years or pollutant names)."""
    return {n for n in numbers(CITATION.sub(" ", answer))
            if not (n <= SMALL_OK and n == int(n)) and not (1900 <= n <= 2100 and n == int(n))}  # not years


NUMBER_SHARE = 0.15  # a section the answer takes a number from must also be on its topic


def body(h: dict) -> str:
    """A section's text without its "(Source: ...)" note (its years are not facts)."""
    return h["text"].split(" (Source: ")[0]


def number_hits(answer: str, hits: list[dict]) -> list[dict]:
    """Sections on the answer's topic that contain one of its numbers: they come from there
    (a number that only happens to be in an unrelated section does not count)."""
    mine = answer_numbers(answer)
    words = content_words(CITATION.sub(" ", answer))
    if not mine or not words:
        return []
    return [h for h in hits if mine & set(numbers(body(h)))
            and len(words & content_words(h["title"] + " " + body(h))) / len(words) >= NUMBER_SHARE]  # fmt: skip


def drawn_on(answer: str, hits: list[dict]) -> list[dict]:
    """For the number check: every section the answer cites, shares USED_SHARE of its words
    with, or takes a number from."""
    words = content_words(CITATION.sub(" ", answer))
    by_number = number_hits(answer, hits)
    return [h for h in hits if f"[{h['doc']}]" in answer or h in by_number
            or (words and len(words & content_words(h["title"] + " " + h["text"])) / len(words) >= USED_SHARE)]  # fmt: skip


def source_line(answer: str, used: list[dict], tools_called: list[str], data_notes) -> str:
    """The answer with one "Source: ..." line: the sources of the knowledge-base sections it
    used, then the data tools'. No line for answers without either (greetings, refusals)."""
    names: list[str] = []
    for h in used:
        src = (h.get("source") or "").rstrip(". ")
        if src and src not in names:
            names.append(src)
    for t in tools_called:
        src = TOOL_SOURCES.get(t)
        if src and src not in names:
            names.append(src)
    if data_notes and any(t in tools_called for t in ("air_now", "forecast")):
        names.append("CAMS model estimate (Copernicus), not a measurement")
    if not names:
        return answer
    # Long section sources are cut to their first part (the publisher and title).
    short = [n if len(n) <= 90 else n.split(";")[0] for n in names[:4]]
    return f"{answer.strip()}\n\nSource: {'; '.join(short).rstrip('.')}."


class ChatService:
    def __init__(self, llm, tools_factory, now=lambda: datetime.now(UTC), llm_general=None, places=frozenset()):
        """`tools_factory(location, lang)` -> Tools for one conversation. `llm_general` (optional)
        answers the questions without data intent (`is_data_question`; `places`: lower-case
        place names that mean data intent), `llm` the rest."""
        self.llm, self.tools_factory, self.now = llm, tools_factory, now
        self.llm_general, self.places = llm_general, frozenset(places)

    def pick(self, question: str):
        if self.llm_general is None or is_data_question(question, self.places):
            return self.llm
        return self.llm_general

    def system(self, location: dict | None, excerpts=()) -> str:
        loc = (f"{location.get('label') or 'shared'} ({location['lat']:.4f}, {location['lon']:.4f}); "
               "use place 'my location' for it") if location else "not shared"  # fmt: skip
        return SYSTEM.format(disclaimer=texts.text("health.disclaimer", LANG),
                             now=texts.ist(self.now()), location=loc,
                             excerpts="\n\n".join(f"[{e['doc']}] {e['title']}: {e['text']}" for e in excerpts) or "(none)")  # fmt: skip

    def answer(
        self, messages: list[dict], lang: str = "en", location: dict | None = None
    ) -> dict:
        """`lang` is the website's language; the answer is in English either way."""
        t0 = time.time()
        tools: Tools = self.tools_factory(location, LANG)
        # Retrieval for every question (small models often skip the search tool).
        last = next(
            (m["content"] for m in reversed(messages) if m["role"] == "user"), ""
        )
        excerpts = tools.kb.search(last, k=4) if last else []
        llm = self.pick(last)
        system = self.system(location, excerpts)
        convo = [{"role": m["role"], "content": m["content"]} for m in messages[-MAX_HISTORY:]
                 if m["role"] in ("user", "assistant") and m.get("content")]  # fmt: skip
        tool_texts: list[str] = []
        tokens_in = tokens_out = 0
        reply = None
        nudged = advised = False
        air_category = None  # from air_now, for the health advice
        for _ in range(MAX_ROUNDS + 2):  # + the reminder and the advice rounds below
            reply = llm.chat(system, convo, SCHEMAS)
            tokens_in += reply.tokens_in
            tokens_out += reply.tokens_out
            if not reply.tool_calls:
                # A question about a route, "now", a forecast, stations or news answered
                # without our data (e.g. from a study's numbers in the knowledge base): one
                # reminder to use the tools. Asking back ("which school?") is fine.
                called = {c["name"] for c in tools.calls}
                # A health or activity question about the air now: the CPCB advice always
                # comes in, even when the model skipped the tool (8B often did, 27 Oct 2026).
                if (not advised and air_category and "health_advice" not in called
                        and HEALTH_WORDS.search(last)):  # fmt: skip
                    advised = True
                    call = {"id": "health_advice_auto", "name": "health_advice",
                            "arguments": {"category": air_category}}  # fmt: skip
                    text = json.dumps(tools.run("health_advice", call["arguments"]), ensure_ascii=False,
                                      default=str)[:MAX_TOOL_CHARS]  # fmt: skip
                    tool_texts.append(text)
                    convo += [{"role": "assistant", "content": "", "tool_calls": [call]},
                              {"role": "tool", "content": text, "tool_call_id": call["id"], "name": "health_advice"}]  # fmt: skip
                    continue
                if (not nudged and DATA_WORDS.search(last) and not called & set(TOOL_SOURCES)
                        and "?" not in (reply.content or "")):  # fmt: skip
                    nudged = True
                    convo += [{"role": "assistant", "content": reply.content or ""},
                              {"role": "user", "content": NUDGE}]  # fmt: skip
                    continue
                break
            convo.append(
                {
                    "role": "assistant",
                    "content": reply.content,
                    "tool_calls": reply.tool_calls,
                }
            )
            for call in reply.tool_calls:
                args = call["arguments"]
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except json.JSONDecodeError:
                        args = {}
                result = tools.run(call["name"], args)
                if call["name"] == "air_now" and isinstance(result, dict) and result.get("category"):
                    air_category = result["category"]
                text = json.dumps(result, ensure_ascii=False, default=str)[
                    :MAX_TOOL_CHARS
                ]
                tool_texts.append(text)
                convo.append(
                    {
                        "role": "tool",
                        "content": text,
                        "tool_call_id": call.get("id", ""),
                        "name": call["name"],
                    }
                )
        answer = (
            reply.content if reply and not reply.tool_calls else ""
        ) or texts.text("assistant.noAnswer", LANG)

        # Number check: the tool results, the user's words, today's date, and the knowledge-base
        # excerpts the answer cites (an uncited excerpt's numbers may be about something else).
        base = (
            tool_texts
            + [m["content"] for m in messages if m["role"] == "user"]
            + [texts.ist(self.now())]
        )

        hits = excerpts + tools.kb_hits  # the knowledge-base texts the model saw

        def known(text: str) -> list[str]:
            return base + [e["text"] for e in drawn_on(text, hits)]

        sources = known(answer)
        bad = ungrounded(answer, sources)
        fixed = False
        if bad:
            convo += [{"role": "assistant", "content": answer},
                      {"role": "user", "content": "Check: these numbers are not in the tool results: " + ", ".join(bad)
                       + ". Rewrite your answer using only numbers from the tool results (or leave them out). "
                       "Reply with the answer only."}]  # fmt: skip
            retry = llm.chat(system, convo, [])
            tokens_in += retry.tokens_in
            tokens_out += retry.tokens_out
            if retry.content:
                answer = retry.content
            sources = known(answer)
            bad = ungrounded(answer, sources)
            if bad:
                for b in sorted(set(bad), key=len, reverse=True):
                    answer = re.sub(rf"(?<![\w.]){re.escape(b)}(?![\w])", "…", answer)
                answer += "\n\n" + texts.text("assistant.numbersRemoved", LANG)
                fixed = True

        # Documents cited from the knowledge base count as sources. Every [citation] leaves the
        # text; the answer ends with one "Source:" line naming where its facts come from.
        raw_answer = answer  # with its [citations]
        given = {e["doc"] for e in hits} | set(tools.sources)
        for cited in re.findall(r"\[([^\]]+)\]", answer):
            if cited in given and cited not in tools.sources:
                tools.sources.append(cited)
            if cited in given or cited.endswith((".md", "categories")) or cited in TOOL_NAMES:
                answer = answer.replace(f" [{cited}]", "").replace(f"[{cited}]", "")
        answer = re.sub(r"\n*\**Sources?:?\**:?[^\n]*$", "", answer.strip())  # a source line of its own

        # Old data: say so even if the model did not.
        said = ("CAMS", "paused", "model")
        if tools.data_notes and not any(w in answer for w in said):
            answer += "\n\n" + texts.text("assistant.dataOld", LANG)
        names = [c["name"] for c in tools.calls]
        disclaimer = texts.text("health.disclaimer", LANG)
        if "health_advice" in names and disclaimer.rstrip(".") not in answer:
            answer = f"{answer}\n\n{disclaimer}"
        # No links in the text (the cards carry them): [title](url) keeps the title, bare URLs go.
        answer = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\1", answer)
        answer = re.sub(r"\s*\(?https?://\S+\)?", "", answer)
        # Last, the line naming where the facts come from.
        used = used_hits(raw_answer, hits, data=any(n in TOOL_SOURCES for n in names))
        for h in used:
            if h["doc"] not in tools.sources:
                tools.sources.append(h["doc"])
        answer = source_line(answer, used, names, tools.data_notes)
        # Asked in Telugu: one line saying the assistant works in English for now.
        if texts.is_telugu(last):
            answer = texts.text("assistant.englishOnly", LANG) + "\n\n" + answer.strip()
        return {
            "answer": answer.strip(),
            "cards": tools.cards,
            "sources": tools.sources,
            "tool_calls": tools.calls,
            "data_notes": tools.data_notes,
            "numbers_checked": not fixed,
            "model": getattr(llm, "name", "?"),
            "seconds": round(time.time() - t0, 2),
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
        }
