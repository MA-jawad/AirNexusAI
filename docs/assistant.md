# "Ask AP Air": the chat assistant

A chat on every page of the website: the air now or the forecast at a place, health advice,
cleaner routes and the best time to leave, news, stations, and how our data and methods work.
The same backend serves the Telegram bot (`docs/telegram.md`). The API is stateless: the
client sends the conversation each time.

It runs on an **open model (Qwen3 8B) on our own Ollama server**, so questions are not sent to
an outside AI service. A Claude API provider is built in but **off** by default
(`AIRQ_ASSISTANT_PROVIDER`). Answers are in **English**; a question in Telugu gets an English
answer that starts with one line saying so (the rest of the website is bilingual).

## 1. How it works

```
question ──▶ POST /api/v1/assistant/chat {messages, lang, location?}
              │ knowledge base: the best excerpts for the question go into the prompt
              ▼
            model (our Ollama, or Claude when switched on)
              │ calls tools (up to 5 rounds) ──▶ our own services
              ▼
            answer ──▶ checks:
                       - every number appears in the tool results, the cited excerpts or
                         the question; otherwise one rewrite, then "…" plus a note;
                       - health → "General guidance, not medical advice." added if missing;
                       - old data → a note added if the answer did not say so;
                       - citations of documents it was not given are removed
              ▼
            {answer, cards, sources, tool_calls, data_notes, numbers_checked, model, seconds, tokens}
```

**Tools** (`backend/services/assistant/tools.py`; they return times already in IST):

| Tool | Does | Card |
|---|---|---|
| `find_place` | Place name → coordinates. Telugu names via our gazetteer; else our Photon geocoder. The same name > 25 km apart = ambiguous (a town beats villages) → the model asks back | – |
| `air_now` | The nearest station's AQI and the latest PM2.5. While the feed is > 3 h old, the CAMS model at the nearest station that reported in the last 30 days, labelled, plus the last measured AQI and how old it is | AQI (+ "Open on map") |
| `forecast` | PM2.5 in 6/12/24 h: our station forecast; while the feed is old, CAMS for those hours (labelled) | forecast |
| `health_advice` | CPCB health impact + our advice, from the website's `strings.ts` (one source) | – |
| `plan_route` | Route planner v2: fastest / cleanest (+ quiet streets for walk and cycle), minutes, km, PM2.5 breathed | route ("Open on map" → `/trip?…`, "Open in Google Maps") |
| `best_time` | Best departure in the next 24 h | best time |
| `news` | News & Updates items | news |
| `station_info` | Stations: status, last reading, latest AQI | stations |
| `search_knowledge` | The knowledge base | – |

**Knowledge base** (`backend/services/assistant/kb.py`):
- **Contents:** `docs/kb/faq.md`, the sourced notes `docs/kb/pollution_basics.md`,
  `health_protection.md` and `standards_policy.md` (each section ends with a "Source:" line),
  the method docs (AQI, map, forecast, routing, city routing, industries, news, fires,
  satellite, languages) and the CPCB categories with their health texts.
- **Search:** bge-m3 multilingual embeddings on our Ollama, plus a little keyword weight; it
  falls back to keyword search (BM25) when the embedding model is unavailable. Embeddings are
  cached in `data/processed/assistant/`.
- **Retrieval for every question:** small models often skip the search tool, so the best
  excerpts always go into the prompt.

**Safety** (system prompt + the checks above):
- Air quality and air pollution in general, health and daily life, AP data, routes and this site; greetings get a short friendly answer. Only clearly unrelated requests (sports scores, homework, films, politics) get a one-sentence refusal with an example question.
- Never invent numbers (checked).
- Health answers are general guidance, not medical advice (added if missing).
- Say when the data is old (added if missing).
- Ask back on ambiguous places.

**Answers:**
- **Answer style:** 3–6 short lines, practical tips, then one **"Source: …"** line. The service
  writes that line from what the answer actually used:
  - the knowledge-base sections it cites as `[document]`, or shares most of its words with, or
    takes a number from (on its topic);
  - the data tools it called (e.g. "CPCB/APPCB stations (our map)", "our route planner");
  - and "CAMS model estimate" while the feed is paused.

  The `[document]` citations leave the text. Greetings and refusals get no source line.
- **Numbers:** only from tool results or knowledge-base text the answer draws on, never
  from memory. A number that only happens to appear in an unrelated section does not count.
- **Health:** a health or activity question about the air now always gets the CPCB advice
  (`health_advice`, called by the service if the model skips it). General health answers end
  with "General guidance, not medical advice."; symptoms
  (breathlessness, chest pain, wheezing, a lasting cough) mean "see a doctor".

## 2. The model server

- **Our own Ollama** on **127.0.0.1:11435** (`scripts/llm.sh`): the binary is unpacked into
  `.cache/ollama/` (Ollama's Linux release tarball, no sudo) and models live in
  `.cache/ollama/models`. Pull the models once:
  `scripts/llm.sh pull qwen3:8b` and `scripts/llm.sh pull bge-m3`.
  Any other Ollama server works too: set `AIRQ_OLLAMA_URL`.
- **Loaded only when asked**, and unloaded after **10 min** without questions (`keep_alive`).
- **Before loading,** the free GPU memory is checked. If it is short, the API answers 503
  with "The assistant is busy right now … Please try again in a minute".
- **Reply length** is capped at 1,024 tokens.

## 3. Settings

| Variable | Default | Meaning |
|---|---|---|
| `AIRQ_ASSISTANT_PROVIDER` | `ollama` | `ollama`, `anthropic` or `off` |
| `AIRQ_ASSISTANT_MODEL` | `qwen3:8b` | Ollama model |
| `AIRQ_ASSISTANT_MODEL_GENERAL` | (empty) | A second Ollama model for questions without data intent (e.g. `qwen3:14b`); empty = one model for all |
| `AIRQ_OLLAMA_URL` | `http://127.0.0.1:11435` | Our Ollama (never 11434) |
| `AIRQ_ANTHROPIC_MODEL` | `claude-haiku-5-5` | Claude model, when the provider is `anthropic` |

## 4. Website

- **Button:** a chat button in the top bar of every page ("Ask AP Air"; an icon on phones). It opens a panel on the right on wider screens and a full-screen sheet on phones.
- **Conversation:** example questions to start with; answers with their cards ("Open on map" goes to our map or trip planner, plus "Open in Google Maps") and their sources.
- **Your location:** "Use my location" sends GPS (it needs HTTPS or localhost).
- **Storage:** the conversation stays in the browser tab only (`sessionStorage`).
- **Language:** the panel follows the site's language switch; the answers are in English.
- **Code:** `frontend/src/components/AskAir.tsx`; texts `chat.*` and `assistant.*` in `strings.ts` (the backend reads the `assistant.*` texts from there too).

## 5. Checks

- **`tests/test_assistant.py`** (a scripted model, no GPU or network): the texts, the number
  check, the tools (CAMS while the feed is old, ambiguous and Telugu places), the chat loop
  with its disclaimer and old-data note, a Telugu question → an English answer, removed
  invented numbers and uncited excerpt numbers, the JSON fallback, the busy check, the API.
- **`tests/test_assistant_general.py`:** the source notes, the source line, numbers from the
  knowledge base only, the data/general rule, the data-tool reminder.
- **`npm run assistant-check`** (website, Playwright; English and Telugu, phone and desktop):
  the button on every page, example questions, answer cards and links, sources, the busy
  message, no sideways scroll. The API answer is replayed, not generated.

## 6. Limits

- **Small models still slip:** they may skip a tool or invent a number; the checks catch the
  numbers, not every wrong word.
- **Speed:** a few seconds to tens of seconds per answer on a shared GPU; the first question
  after 10 idle minutes also waits for the model to load.
- **English only** for now; Telugu place names in questions are still understood (gazetteer).
- **The knowledge base is a draft:** sourced, but not reviewed by a health professional.
  Health answers are general guidance, not medical advice.
