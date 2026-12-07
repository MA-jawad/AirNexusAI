import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { STRINGS, type Key, type Lang } from "./strings";

// English / Telugu. The choice is remembered on the device (localStorage; private windows
// and blocked storage simply start in English). Changing the language remounts the page
// (Layout keys <main> by language), so helpers outside components (dates, durations) can
// read the current language from `currentLang`.

const STORE = "airq.lang";
let current: Lang = readStored();

function readStored(): Lang {
  try {
    return localStorage.getItem(STORE) === "te" ? "te" : "en";
  } catch {
    return "en";
  }
}

export function currentLang(): Lang {
  return current;
}

/** Text for `key` in the current language, with {name} parts filled from `vars`. */
export function tr(key: Key, vars?: Record<string, string | number>, lang: Lang = current): string {
  const text: string = STRINGS[key][lang] || STRINGS[key].en;
  return vars ? text.replace(/\{(\w+)\}/g, (m, k) => (k in vars ? String(vars[k]) : m)) : text;
}

const Ctx = createContext<{ lang: Lang; setLang: (l: Lang) => void }>({ lang: "en", setLang: () => {} });

export function LangProvider({ children }: { children: ReactNode }) {
  const [lang, setState] = useState<Lang>(current);
  const setLang = useCallback((l: Lang) => {
    current = l;
    try {
      localStorage.setItem(STORE, l);
    } catch {
      // storage blocked: the choice lasts for this visit only
    }
    setState(l);
  }, []);
  useEffect(() => {
    document.documentElement.lang = lang === "te" ? "te" : "en";
  }, [lang]);
  return <Ctx.Provider value={{ lang, setLang }}>{children}</Ctx.Provider>;
}

export function useLang() {
  return useContext(Ctx);
}

/** t(key, vars) in the language chosen in the top bar. */
export function useT() {
  const { lang } = useContext(Ctx);
  return useCallback((key: Key, vars?: Record<string, string | number>) => tr(key, vars, lang), [lang]);
}

/** CPCB category name ("Poor") in the current language. */
export function catName(name: string): string {
  return `cat.${name}` in STRINGS ? tr(`cat.${name}` as Key) : name;
}

export type { Key, Lang };
