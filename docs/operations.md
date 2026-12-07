# Operations: start, stop, check (18 Oct 2026)

Everything runs by itself in tmux session `airq` on the server, without sudo. After a PC
restart it starts again, and a watchdog restarts what stops and tells the developer on
Telegram.

## 1. The pieces

| Piece | tmux window | What | Check |
|---|---|---|---|
| `llm` | `llm` | Our Ollama on 127.0.0.1:11435 (`scripts/llm.sh`, `docs/assistant.md`) | `/api/version` answers |
| `router` | `router` | GraphHopper on 127.0.0.1:8020 (`scripts/router.sh`) | `/health` answers |
| `api` | `api-8010` | The API (`python -m backend --port 8010 --reload`) | `/api/v1/status` answers |
| `web` | `web-5180` | The website (Vite on 5180) | the page answers |
| `live` | `live` | The hourly live loop (`scripts/live_loop.sh`) | the window runs and the last good run is < 2.5 h old |
| `weather` | `weather` | ERA5 backfill (`pipeline.openmeteo_weather`), started only while chunks are left (138 on 18 Oct, about 10 days) | not watched (a one-off backfill) |
| `cams` | `cams` | CAMS history (`pipeline.cams --set cams`), started only while past years are missing (none on 18 Oct: complete) | not watched |
| `telegram` | `telegram` | The bot (`scripts/telegram.sh`, `docs/telegram.md`) | it polled Telegram < 5 min ago (heartbeat file) |
| (data) | – | The newest station reading, from the API | < 6 h old |
| (satellite) | – | The newest AOD / NO₂ / CO day (`pipeline.gee --daily` in the live loop, `docs/gee.md`) and the Earth Engine login | ≤ 5 days old; login not expired |

## 2. Start, stop, check

| What | Command |
|---|---|
| Start everything (skips what already runs; resumes the watchdog) | `scripts/start_all.sh` |
| Start some pieces | `scripts/start_all.sh api web` |
| Restart one piece | `scripts/start_all.sh --restart router` |
| Stop everything (pauses the watchdog; the tmux session stays) | `scripts/stop_all.sh` |
| Stop some pieces (the watchdog restarts them within 10 min) | `scripts/stop_all.sh telegram` |
| Health report | `.venv/bin/python -m backend.ops check`, or `/status` to the bot (admin only) |
| Look at a piece | `tmux attach -t airq`, then Ctrl-b w |

**What the scripts take care of:**
- **The live loop:** `stop_all.sh` lets a running hourly run finish first (at most 10 min).
- **API and website:** they start as `scripts/dev.sh` starts them: a shell in the window with the server typed into it, so Ctrl-C in the window leaves a shell.
- **Working on one piece by hand:** stop it with `scripts/stop_all.sh <piece>` and pause the watchdog with `touch data/logs/watchdog.pause`; `scripts/start_all.sh` resumes it.

## 3. After a PC restart: the user crontab

There is no sudo, so no system service. The user's own crontab does it instead (`cron` runs on this PC, and users may have a crontab). `scripts/install_cron.sh` adds two lines, keeping any others:

```
@reboot sleep 60 && …/scripts/start_all.sh >> …/data/logs/start_all.log 2>&1   # ap-air-quality
*/10 * * * * …/scripts/watchdog.sh                                               # ap-air-quality
```

- **See them:** `crontab -l`.
- **Remove them:** `scripts/install_cron.sh remove`.
- **When the reboot start runs:** after the PC starts, not after a log-in. The tmux session is there when you connect; `tmux attach -t airq`.
- **Nothing needs sudo,** so nothing was left out.
- **Caveat:** the server must start up by itself after a power cut. That is a BIOS setting, out of our hands.

## 4. The watchdog

`scripts/watchdog.sh` runs `python -m backend.ops watchdog` every 10 minutes and logs to `data/logs/watchdog.log` (the newest 5,000 lines are kept). Each round:

1. **Checks every piece** of the table above.
2. **A piece is down:** it is restarted once (`start_all.sh --restart <piece>`), and the watchdog waits for it (the router up to 5 min, the live loop up to 7 min for its first run).
   - **It works again:** a short "♻️ … restarted it, works again" message.
   - **Still down:** an alert, "⚠️ AP Air: router (8020): not answering. Restarted once, still down. Since …".
3. **Station data older than 6 h:** an alert at once. There is nothing to restart: the feed is CPCB's (see `docs/data_pipeline.md`).
   - **Reminder:** while the data stays old, one reminder a day, at 9:00 IST.
   - **Back:** as soon as new data arrives, "✅ AP Air: station data is back: …".
   - **Satellite data** works the same way: an alert when the newest day is more than 5 days old or the Earth Engine login has expired, a reminder at 9:00 IST, "✅ … is back" when fixed.
4. **No repeats (other problems):** the same problem is not alerted again within 6 hours. After 6 hours, one more restart and one more alert.
5. **Fixed:** when an alerted problem is gone, a short "✅ … works again" message.

**Other rules:**
- **One round at a time** (`flock`): a slow round makes the next one skip.
- **Paused** while `data/logs/watchdog.pause` exists (`scripts/stop_all.sh` creates it, `scripts/start_all.sh` removes it).
- **State** (open problems, last alert): `data/logs/watchdog_state.json`.

**While the CPCB feed is paused** (since 13 Oct), the station-data reminder comes once a day at 9:00 IST until the feed is back. Then the "✅ station data is back" message comes at the next round (within 10 min).

**Alerts go to `ADMIN_CHAT_ID` in `.env`.** It is never printed or logged. To set or change it:
1. Run `.venv/bin/python -m backend.ops pair`. It prints a one-time code, valid 30 min.
2. Send `/admin <code>` to your bot from your own Telegram.
3. The bot saves your chat id in `.env` and answers "Saved…". The code works once.

The admin, and only the admin, may then use `/status` in the bot. Anyone else gets the help text.

**Why not the /start message:** the bot doesn't keep chat ids (only a scrambled number, `docs/telegram.md`). Telegram gives each message to the bot only once, so a /start sent earlier can't be fetched again.

## 5. Files

| File | What |
|---|---|
| `scripts/start_all.sh`, `scripts/stop_all.sh` | Start / stop |
| `scripts/watchdog.sh`, `backend/ops.py` | The watchdog, the checks, the report, the admin pairing |
| `scripts/install_cron.sh` | The crontab lines |
| `data/logs/start_all.log` | Starts after a reboot and restarts by the watchdog |
| `data/logs/watchdog.log`, `watchdog_state.json`, `watchdog.pause` | The watchdog's log, state and pause switch |
| `data/logs/telegram_heartbeat` | Touched by the bot after every poll |
| `tests/test_ops.py` | The watchdog's rules with fake checks: restart once, alert, no repeat within 6 h, station data reminded daily at 9:00 IST and "back", fixed, unsent alert retried, pause |

The website's Privacy & Terms page (`/explore/privacy`, linked in the footer) states what is stored, the data licences and the limits.
