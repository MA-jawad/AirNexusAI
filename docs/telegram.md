# "Ask AP Air" on Telegram (18 Oct 2026)

The website's chat assistant (`docs/assistant.md`) as a Telegram bot (create your own with @BotFather and put its token in `.env`).
Same tools, same rules, same model (Qwen3 8B on our Ollama), English only.

## 1. Start and stop

| | Command |
|---|---|
| **Start** | `tmux new-window -d -t airq: -n telegram -c "$PWD" scripts/telegram.sh` |
| **Stop** | `tmux kill-window -t airq:telegram` |
| **Watch** | `tmux select-window -t airq:telegram`, or `tail -f data/logs/telegram.log` |

**Needs:**
- `TELEGRAM_BOT_TOKEN` in `.env`. It is never printed: it is removed from every log line and error.
- The `llm` window (our Ollama) for free questions.
- The `router` window for `/route`.

**How it runs:**
- **Restarts itself:** `scripts/telegram.sh` restarts the bot when it crashes. It waits 10 s, longer if it keeps crashing (up to 5 min).
- **Missing or refused token:** the bot stops for good (exit 2), because restarting cannot fix it.
- **Network down:** the bot keeps retrying (5 s, doubling up to 5 min).

**Long polling:**
- The bot asks Telegram for new messages and Telegram holds the request for up to 50 s, so no public server or open port is needed.
- The lab network reaches `api.telegram.org` (checked 18 Oct 2026).
- Only one copy may run at a time. Telegram refuses a second poller, so don't start the bot on another PC with the same token.

## 2. What it does

| You send | The bot | Model? |
|---|---|---|
| `/start` | Welcome, examples, a "📍 Share my location" button | no |
| `/help` | The commands | no |
| `/air Vijayawada` | The air now: category, AQI or the labelled CAMS estimate, the station and its distance, the data's age, health advice + "General guidance, not medical advice." | no (tools only) |
| `/route Guntur to Vijayawada by bike` | Fastest and cleanest route (minutes, km, PM2.5 breathed), the saving, a **Google Maps link**. Modes: car (default), bike / two-wheeler / scooter, bus, cycle, walk | no (tools only) |
| A shared location | The air near you; later questions can say "near me" (kept 30 min) | no |
| Any question | The chat assistant, with the last 3 questions and answers as context | yes |
| `/forget` | Forgets this chat and the location | no |
| `/privacy` | What is stored and for how long (section 4) | no |
| A Telugu question | An English answer with one line: "Ask AP Air works in English for now (ప్రస్తుతం ఇంగ్లీష్‌లో మాత్రమే)." | yes |
| Stickers, photos, voice | "I can read text messages and shared locations only." | no |

**Rules:** the same as the website, enforced by the same code (`backend/services/assistant/chat.py`):
- numbers only from the tools (checked; unchecked numbers become "…" with a note);
- health = general guidance, not medical advice;
- old data is said plainly.

`/air` and `/route` write their text straight from the tool results, so every number is the tool's.

**Links:**
- Our website isn't public yet, so the bot sends **no** links to our map, only Google Maps links.
- Set `AIRQ_PUBLIC_URL=https://…` (or `PUBLIC_URL`) in the environment and restart the bot: map links then appear as "Our map: …".
- Local addresses (127.0.0.1, localhost) are ignored.

**Other limits:**
- Private chats only: messages in groups are ignored.
- Messages older than 10 min (sent while the bot was off) get "Sorry, I was offline… please ask again."

## 3. The shared GPU

- **One answer at a time:** a single worker runs the model for one question at a time; the other questions wait.
- **"One moment…":** sent first when the model must load (not used in the last 10 min, so it must load first) or someone else's question is being answered.
- **"busy, try again in a minute":** when 4 questions are already waiting, or the GPU has no room to load the model (the same check as the website).
- **No model needed:** `/air`, `/route` and locations never wait for the model.

## 4. Limits and what is stored

**Rate limit, per user:**
- 5 messages a minute and 100 a day;
- over the limit, the bot says so once ("You're sending messages quickly. Please wait a minute…") and ignores the rest until the minute has passed.

| What | Where | How long |
|---|---|---|
| The last 3 questions and answers of a chat, a shared location | Memory only | 30 min after the last message, or until `/forget` or a bot restart |
| Message times (for the rate limit) | Memory only | 24 h |
| Each question or command, the answer, the tools used, seconds, outcome (ok / busy / error) | `data/logs/telegram_messages.jsonl` (gitignored) | **7 days**, then deleted (checked hourly) |
| Bot log: time, scrambled user, kind, outcome, seconds; **no message text** | `data/logs/telegram.log` | Until deleted by hand |

**What the logs never hold:**
- **User ids:** the logs hold a scrambled user number: a keyed hash (HMAC-SHA256, key in `data/logs/telegram_salt`, 12 characters). It is not the Telegram id, name or username.
- **Locations:** shared locations are never written to disk (the log says "(location shared)").
- **Telegram's own copy:** Telegram keeps the chat itself, as with any bot. That's outside our control.

**Why 7 days:** long enough to look into a wrong answer someone reports; short enough not to build up a record. Delete the file at any time; nothing depends on it.

## 5. Code and tests

- **`backend/bots/telegram.py`:** the Bot API client (the token is never in errors), the message handling, `/air` and `/route` texts, rate limit, message log, `main()`.
- **`backend/main.py` `make_tools`:** the assistant's tools, shared by the website chat and the bot. `backend/config.py` `public_url`.
- **`tests/test_telegram.py`** (14 tests) runs against a **fake Telegram server** (httpx MockTransport), with a scripted model and fake data. It covers:
  - the commands; `/air` with old data; map links only with a public URL;
  - ambiguous, unknown and missing places; `/route` text and the Google link;
  - shared location and "near me"; free questions with history; Telugu → English;
  - "One moment…" and busy; the assistant off and errors;
  - groups, old messages and stickers;
  - the rate limit; the 7-day log without ids or locations; the token never shown.
- **Real test:** from a phone, message your bot. Try `/start`, `/air Guntur`, `/route Guntur to Vijayawada by bike`, a shared location, "Is it safe to jog now in Vijayawada?", and a question in Telugu.

**Since 27 Oct 2026** the bot answers general questions too (masks, purifiers, Diwali, NCAP …;
`docs/assistant.md` §8). Answers end with a readable "Source: …" line; the file names
("Sources: faq.md") are listed only when an answer has no such line.
