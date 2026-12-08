import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { api, ApiError } from "../api/client";
import type { ChatCard, ChatMessage, ChatReply } from "../api/types";
import { catName, useLang, useT, type Key } from "../i18n";
import { CATEGORIES } from "../lib/aqi";

// "Ask AP Air" (docs/assistant.md): a chat panel opened from the top bar on every page. The
// answer's numbers come from our data (the server checks them); the cards below an answer
// are built from the same data, with "Open on map" and "Open in Google Maps" links. The
// conversation stays in this browser tab only (sessionStorage).

const STORE = "airq.chat";
interface Turn {
  role: "user" | "assistant";
  content: string;
  reply?: ChatReply;
  error?: boolean;
}

function load(): Turn[] {
  try {
    return JSON.parse(sessionStorage.getItem(STORE) ?? "[]");
  } catch {
    return [];
  }
}

function catStyle(name: unknown) {
  const c = CATEGORIES.find((x) => x.name === name);
  return c ? { background: c.color, color: c.ink } : undefined;
}

// The model writes a little Markdown (**bold**, *italic*, `code`, lists, # headings): show it as
// formatting, never as raw marks. Plain text in, React elements out (no HTML is parsed).
type Block = { kind: "p" | "h"; text: string } | { kind: "ul" | "ol"; items: string[] };

function blocks(text: string): Block[] {
  const out: Block[] = [];
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    if (!line) continue;
    const item = /^(?:([-*•])|\d+[.)])\s+(.*)$/.exec(line);
    if (item) {
      const kind = item[1] ? "ul" : "ol";
      const last = out.at(-1);
      if (last && (last.kind === "ul" || last.kind === "ol") && last.kind === kind) last.items.push(item[2]);
      else out.push({ kind, items: [item[2]] });
      continue;
    }
    const h = /^#+\s*(.*)$/.exec(line);
    out.push(h ? { kind: "h", text: h[1] } : { kind: "p", text: line });
  }
  return out;
}

function inline(s: string): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /\*\*(.+?)\*\*|\*(\S(?:[^*]*?\S)?)\*|`([^`]+)`/g;
  let last = 0;
  for (let m = re.exec(s); m; m = re.exec(s)) {
    if (m.index > last) out.push(s.slice(last, m.index));
    if (m[1] != null) out.push(<strong key={m.index}>{m[1]}</strong>);
    else if (m[2] != null) out.push(<em key={m.index}>{m[2]}</em>);
    else out.push(m[3]);
    last = re.lastIndex;
  }
  if (last < s.length) out.push(s.slice(last));
  return out;
}

function Formatted({ text }: { text: string }) {
  return blocks(text).map((b, i) =>
    "items" in b ? (
      <b.kind key={i} className={`${b.kind === "ul" ? "list-disc" : "list-decimal"} space-y-0.5 pl-5`}>
        {b.items.map((x, k) => <li key={k}>{inline(x)}</li>)}
      </b.kind>
    ) : (
      <p key={i} className={b.kind === "h" ? "font-semibold" : undefined}>{inline(b.text)}</p>
    ),
  );
}

function MapLink({ to, onGo }: { to?: string; onGo: () => void }) {
  const t = useT();
  if (!to) return null;
  return (
    <Link to={to} onClick={onGo} className="inline-flex min-h-9 items-center font-semibold text-blue-800 hover:underline dark:text-blue-300">
      {t("chat.openMap")} →
    </Link>
  );
}

function Card({ card, onGo }: { card: ChatCard; onGo: () => void }) {
  const t = useT();
  const box = "mt-2 rounded-xl border border-neutral-200 bg-white p-3 text-sm text-neutral-800 dark:border-neutral-700 dark:bg-neutral-800 dark:text-neutral-100";
  const c = card as Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any
  if (card.type === "aqi") {
    return (
      <div className={box} data-card="aqi">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-semibold">{c.place}</span>
          <span className="rounded-md px-2 py-0.5 text-xs font-semibold" style={catStyle(c.category)}>{catName(String(c.category))}</span>
          {c.aqi != null && <span className="tabular-nums">AQI {c.aqi}</span>}
          {c.pm25 != null && <span className="tabular-nums">PM2.5 {Math.round(c.pm25)} µg/m³</span>}
        </div>
        {c.model && <p className="mt-1 text-xs font-semibold text-violet-900 dark:text-violet-300">◆ {t("cams.label")}</p>}
        <p className="mt-1 text-xs text-neutral-600 dark:text-neutral-400">{c.station} · {c.station_km} km · {c.time}</p>
        <MapLink to={c.map_link} onGo={onGo} />
      </div>
    );
  }
  if (card.type === "forecast") {
    return (
      <div className={box} data-card="forecast">
        <p className="font-semibold">{c.place}</p>
        {c.model && <p className="text-xs font-semibold text-violet-900 dark:text-violet-300">◆ {t("cams.label")}</p>}
        <ul className="mt-1 grid grid-cols-3 gap-1 text-center text-xs">
          {(c.items as Record<string, any>[]).map((i) => ( // eslint-disable-line @typescript-eslint/no-explicit-any
            <li key={i.hours_ahead} className="rounded-lg border border-neutral-200 p-1 dark:border-neutral-700">
              <p>{t("chat.inHours", { h: i.hours_ahead })}</p>
              <p className="mx-auto mt-0.5 w-fit rounded px-1 font-semibold" style={catStyle(i.category)}>{catName(String(i.category))}</p>
              <p className="tabular-nums">{Math.round(i.pm25)} µg/m³</p>
            </li>
          ))}
        </ul>
        <MapLink to={c.map_link} onGo={onGo} />
      </div>
    );
  }
  if (card.type === "route" || card.type === "best_time") {
    const routes = (c.routes ?? {}) as Record<string, Record<string, number | string>>;
    return (
      <div className={box} data-card={card.type}>
        <p className="font-semibold">{c.from} → {c.to}</p>
        <p className="text-xs text-neutral-600 dark:text-neutral-400">
          {t(`mode.${c.mode}` as Key)}{c.depart ? ` · ${c.depart}` : ""}
        </p>
        {card.type === "best_time" && (
          <p className="mt-1">{t("chat.best", { t: String(c.best_departure), p: String(c.saving_percent) })}</p>
        )}
        {Object.entries(routes).map(([kind, r]) => (
          <p key={kind} className="mt-1 text-xs">
            <span className="font-semibold">{kind === "quiet_streets" ? t("routes.quiet.title") : t(`kind.${kind}` as Key)}:</span>{" "}
            {t("chat.route", { m: r.minutes, km: r.km, v: r.pm25_breathed_mean })}
            {r.same_roads_as ? ` (${t("chat.same")})` : ""}
          </p>
        ))}
        <div className="flex flex-wrap gap-x-4">
          <MapLink to={c.map_link} onGo={onGo} />
          {c.google_link && (
            <a href={c.google_link} target="_blank" rel="noopener noreferrer" className="inline-flex min-h-9 items-center font-semibold text-blue-800 hover:underline dark:text-blue-300">
              {t("chat.google")} ↗
            </a>
          )}
        </div>
      </div>
    );
  }
  if (card.type === "news") {
    return (
      <div className={box} data-card="news">
        <ul className="space-y-1">
          {(c.items as Record<string, any>[]).slice(0, 4).map((i, k) => ( // eslint-disable-line @typescript-eslint/no-explicit-any
            <li key={k} className="text-xs">
              {i.link ? <a href={i.link} target="_blank" rel="noopener noreferrer" className="font-semibold text-blue-800 hover:underline dark:text-blue-300">{i.title}</a> : <span className="font-semibold">{i.title}</span>}
              <span className="text-neutral-500"> · {i.time}</span>
            </li>
          ))}
        </ul>
        <MapLink to="/news" onGo={onGo} />
      </div>
    );
  }
  if (card.type === "stations") {
    return (
      <div className={box} data-card="stations">
        <ul className="space-y-0.5 text-xs">
          {(c.items as Record<string, any>[]).map((s) => ( // eslint-disable-line @typescript-eslint/no-explicit-any
            <li key={s.id}>
              <Link to={`/map?station=${s.id}`} onClick={onGo} className="font-semibold text-blue-800 hover:underline dark:text-blue-300">{s.station}</Link>
              {" · "}{s.status}{s.last_reading ? ` · ${s.last_reading}` : ""}
            </li>
          ))}
        </ul>
      </div>
    );
  }
  return null;
}

export function ChatIcon() {
  return (
    <svg viewBox="0 0 24 24" className="size-5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" aria-hidden="true">
      <path d="M4 5h16v11H9l-5 4z" />
      <path d="M8 9h8M8 12h5" />
    </svg>
  );
}

/** The panel: right side on wider screens, full screen on phones. */
export default function AskAir({ open, onClose }: { open: boolean; onClose: () => void }) {
  const t = useT();
  const { lang } = useLang();
  const [turns, setTurns] = useState<Turn[]>(load);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [here, setHere] = useState<{ lat: number; lon: number } | null>(null);
  const [hereError, setHereError] = useState<string | null>(null);
  const end = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    try {
      sessionStorage.setItem(STORE, JSON.stringify(turns.slice(-30)));
    } catch {
      // storage blocked: the chat lasts for this page view
    }
    end.current?.scrollIntoView({ block: "end" });
  }, [turns, busy]);
  useEffect(() => {
    if (open) input.current?.focus();
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const esc = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [open, onClose]);

  const send = async (q: string) => {
    const question = q.trim();
    if (!question || busy) return;
    const next: Turn[] = [...turns, { role: "user", content: question }];
    setTurns(next);
    setText("");
    setBusy(true);
    const messages: ChatMessage[] = next.filter((m) => !m.error).map((m) => ({ role: m.role, content: m.content })).slice(-12);
    try {
      const reply = await api.assistant({ messages, lang, ...(here ? { location: { ...here, label: t("chat.myLocation") } } : {}) });
      setTurns((s) => [...s, { role: "assistant", content: reply.answer, reply }]);
    } catch (e) {
      const msg = e instanceof ApiError && e.status === 503 ? e.message : t("chat.error");
      setTurns((s) => [...s, { role: "assistant", content: msg, error: true }]);
    } finally {
      setBusy(false);
    }
  };

  const locate = () => {
    if (!window.isSecureContext || !navigator.geolocation) {
      setHereError(t("routes.locate.https"));
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (p) => {
        setHere({ lat: p.coords.latitude, lon: p.coords.longitude });
        setHereError(null);
      },
      () => setHereError(t("routes.locate.failed")),
      { timeout: 15000, maximumAge: 300000 },
    );
  };

  if (!open) return null;
  const examples: Key[] = ["chat.ex1", "chat.ex2", "chat.ex3"];
  return (
    <aside
      role="dialog"
      aria-label={t("chat.title")}
      className="fixed inset-0 z-50 flex flex-col bg-neutral-50 text-neutral-900 md:inset-auto md:bottom-4 md:right-4 md:top-16 md:w-[26rem] md:rounded-2xl md:border md:border-neutral-200 md:shadow-xl dark:bg-neutral-900 dark:text-neutral-100 dark:md:border-neutral-700"
    >
      <header className="flex items-center gap-2 border-b border-neutral-200 px-4 py-2 pt-[max(0.5rem,env(safe-area-inset-top))] dark:border-neutral-700">
        <ChatIcon />
        <h2 className="font-semibold">{t("chat.title")}</h2>
        {turns.length > 0 && (
          <button type="button" onClick={() => setTurns([])} className="ml-auto min-h-9 px-2 text-xs font-semibold text-neutral-600 hover:underline dark:text-neutral-300">
            {t("chat.clear")}
          </button>
        )}
        <button type="button" onClick={onClose} aria-label={t("chat.close")}
          className={`${turns.length ? "" : "ml-auto "}flex size-9 items-center justify-center rounded-lg text-xl hover:bg-neutral-200 dark:hover:bg-neutral-800`}>
          ×
        </button>
      </header>
      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 py-3" aria-live="polite">
        {turns.length === 0 && (
          <div className="space-y-2 text-sm">
            <p className="text-neutral-700 dark:text-neutral-300">{t("chat.intro")}</p>
            {examples.map((k) => (
              <button key={k} type="button" lang="en" onClick={() => send(t(k))}
                className="block min-h-9 w-full rounded-xl border border-neutral-300 bg-white px-3 py-1.5 text-left hover:border-blue-400 dark:border-neutral-700 dark:bg-neutral-800">
                {t(k)}
              </button>
            ))}
          </div>
        )}
        {turns.map((m, i) =>
          m.role === "user" ? (
            <p key={i} className="ml-auto w-fit max-w-[85%] whitespace-pre-line rounded-2xl rounded-br-sm bg-blue-700 px-3 py-2 text-sm text-white">
              {m.content}
            </p>
          ) : (
            <div key={i} className="max-w-[95%]" data-answer>
              {m.error ? (
                <p className="whitespace-pre-line rounded-2xl rounded-bl-sm bg-amber-50 px-3 py-2 text-sm text-amber-900">{m.content}</p>
              ) : (
                <div lang="en" className="space-y-1.5 rounded-2xl rounded-bl-sm bg-white px-3 py-2 text-sm shadow-sm dark:bg-neutral-800">
                  <Formatted text={m.content} />
                </div>
              )}
              {m.reply?.cards.map((c, k) => <Card key={k} card={c} onGo={() => window.matchMedia("(max-width: 767px)").matches && onClose()} />)}
              {m.reply && m.reply.sources.length > 0 && !m.reply.answer.includes("\nSource: ") && (
                <p className="mt-1 text-[11px] text-neutral-500">{t("chat.sources")}: {m.reply.sources.join(", ")}</p>
              )}
            </div>
          ),
        )}
        {busy && <p className="text-sm text-neutral-600 dark:text-neutral-400" role="status">{t("chat.thinking")}</p>}
        <div ref={end} />
      </div>
      <form
        className="border-t border-neutral-200 px-3 pb-[max(0.5rem,env(safe-area-inset-bottom))] pt-2 dark:border-neutral-700"
        onSubmit={(e) => {
          e.preventDefault();
          send(text);
        }}
      >
        <div className="flex items-end gap-2">
          <textarea
            ref={input}
            rows={2}
            value={text}
            maxLength={1000}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                send(text);
              }
            }}
            placeholder={t("chat.placeholder")}
            aria-label={t("chat.placeholder")}
            className="min-h-11 flex-1 resize-none rounded-xl border border-neutral-300 bg-white px-3 py-2 text-base text-neutral-900 dark:border-neutral-700 dark:bg-neutral-800 dark:text-neutral-100"
          />
          <button type="submit" disabled={busy || !text.trim()}
            className="min-h-11 rounded-xl bg-blue-700 px-4 font-semibold text-white disabled:bg-neutral-400">
            {t("chat.send")}
          </button>
        </div>
        <div className="mt-1 flex flex-wrap items-center gap-x-3 text-[11px] text-neutral-600 dark:text-neutral-400">
          <button type="button" onClick={locate} aria-pressed={here != null} className="min-h-8 font-semibold text-blue-800 hover:underline dark:text-blue-300">
            {here ? t("chat.locationOn") : t("chat.useLocation")}
          </button>
          {hereError && <span>{hereError}</span>}
          <span>{t("chat.footer")}</span>
        </div>
      </form>
    </aside>
  );
}
