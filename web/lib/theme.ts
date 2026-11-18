"use client";

import { useCallback, useEffect, useState } from "react";

export type Theme = "dark" | "light";
const KEY = "civion-theme";

/** Скрипт до отрисовки: сохранённая тема, иначе системная, иначе тёмная (по умолчанию). */
export const THEME_INIT_SCRIPT =
  '(function(){try{var t=localStorage.getItem("' +
  KEY +
  '");if(t!=="light"&&t!=="dark"){t=window.matchMedia("(prefers-color-scheme: light)").matches?"light":"dark"}document.documentElement.setAttribute("data-theme",t)}catch(e){document.documentElement.setAttribute("data-theme","dark")}})();';

export function readTheme(): Theme {
  if (typeof document === "undefined") return "dark";
  return document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark";
}

export function useTheme(): [Theme, (t: Theme) => void] {
  const [theme, setTheme] = useState<Theme>("dark");
  useEffect(() => {
    setTheme(readTheme());
    const on = () => setTheme(readTheme());
    window.addEventListener("civion-theme", on);
    return () => window.removeEventListener("civion-theme", on);
  }, []);
  const set = useCallback((t: Theme) => {
    document.documentElement.setAttribute("data-theme", t);
    try {
      localStorage.setItem(KEY, t);
    } catch {
      /* хранилище недоступно – тема просто не запомнится */
    }
    window.dispatchEvent(new Event("civion-theme"));
    setTheme(t);
  }, []);
  return [theme, set];
}
