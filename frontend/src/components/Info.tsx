import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useT } from "../i18n";

const WIDTH = 288; // px; about 50 characters a line
const WIDE = 380; // px; about 65 characters a line

/** "ⓘ": details behind a small button (docs/ux_v2.md, "less text"). The popup is placed next
 *  to the button with fixed positioning (scrolling panels can't clip it) and closes on Esc,
 *  a tap elsewhere or scrolling. `text` makes it a link-like button ("ⓘ How is this calculated?"). */
export default function Info({ label, text, children, className = "", wide = false }: {
  /** What the details are about (screen readers; also the popup's name). */
  label: string;
  /** Visible words after the ⓘ (none: the ⓘ alone). */
  text?: string;
  children: ReactNode;
  className?: string;
  /** A wider popup (route details: three lines). */
  wide?: boolean;
}) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ left: number; top: number; above: boolean } | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const popup = useRef<HTMLDivElement>(null);
  const id = useId();

  useLayoutEffect(() => {
    if (!open || !button.current) return;
    const r = button.current.getBoundingClientRect();
    const w = Math.min(wide ? WIDE : WIDTH, window.innerWidth - 16);
    const left = Math.max(8, Math.min(r.left, window.innerWidth - w - 8));
    const h = popup.current?.offsetHeight ?? 80;
    const above = r.bottom + 6 + h > window.innerHeight - 8 && r.top - 6 - h > 8;
    setPos({ left, top: above ? r.top - 6 - h : r.bottom + 6, above });
  }, [open, wide]);

  useEffect(() => {
    if (!open) return;
    const close = (e: Event) => {
      const target = e.target as Node;
      if (popup.current?.contains(target) || button.current?.contains(target)) return;
      setOpen(false);
    };
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setOpen(false);
        button.current?.focus();
      }
    };
    const opened = Date.now();
    const scrolled = (e: Event) => {
      // A scroll right after opening is the tap's own scrolling into view, not the user's.
      if (Date.now() - opened > 300 && !popup.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", close);
    document.addEventListener("keydown", key);
    window.addEventListener("scroll", scrolled, true);
    window.addEventListener("resize", () => setOpen(false), { once: true });
    return () => {
      document.removeEventListener("pointerdown", close);
      document.removeEventListener("keydown", key);
      window.removeEventListener("scroll", scrolled, true);
    };
  }, [open]);

  return (
    <>
      <button
        ref={button}
        type="button"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        aria-label={text ? undefined : t("info.about", { what: label })}
        title={text ? undefined : t("info.about", { what: label })}
        onClick={(e) => {
          e.stopPropagation();
          e.preventDefault(); // inside a <summary>: don't open or close the details
          setOpen((o) => !o);
        }}
        className={`inline-flex min-h-6 min-w-6 shrink-0 items-center justify-center gap-1 rounded-full align-middle text-[13px] font-semibold leading-none text-blue-800 hover:bg-blue-50 ${className}`}
      >
        <span aria-hidden="true">ⓘ</span>
        {text && <span className="text-[11px] underline-offset-2 hover:underline">{text}</span>}
      </button>
      {open &&
        createPortal(
          <div
            ref={popup}
            id={id}
            role="dialog"
            aria-label={label}
            data-info-popup=""
            style={{ left: pos?.left ?? -9999, top: pos?.top ?? 0, width: Math.min(wide ? WIDE : WIDTH, window.innerWidth - 16) }}
            className="fixed z-[60] rounded-lg border border-neutral-200 bg-white p-2.5 text-xs leading-snug text-neutral-800 shadow-lg dark:border-neutral-700 dark:bg-neutral-900 dark:text-neutral-100"
          >
            {children}
          </div>,
          document.body,
        )}
    </>
  );
}
