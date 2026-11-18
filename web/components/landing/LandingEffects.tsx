"use client";

import { useEffect } from "react";

/** Поведение лендинга: плавная прокрутка к якорям, навигация по главам пробелом, появление блоков. */
export function LandingEffects() {
  useEffect(() => {
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const chapters = Array.from(document.querySelectorAll<HTMLElement>("main > section"));
    const topOf = (el: Element) => el.getBoundingClientRect().top + window.scrollY;
    const go = (y: number) => window.scrollTo({ top: Math.max(0, y), behavior: reduce ? "auto" : "smooth" });

    const onClick = (e: MouseEvent) => {
      const a = (e.target as Element | null)?.closest<HTMLAnchorElement>("a[data-go]");
      if (!a) return;
      const id = (a.getAttribute("href") || "").slice(1);
      const el = id ? document.getElementById(id) : null;
      if (el) {
        e.preventDefault();
        go(topOf(el));
      }
    };

    const onKey = (e: KeyboardEvent) => {
      if (e.code !== "Space") return;
      if ((e.target as Element | null)?.closest?.("input, textarea, select, button, a, [contenteditable]")) return;
      e.preventDefault();
      const y = window.scrollY;
      const tops = chapters.map(topOf);
      let t: number | null = null;
      if (e.shiftKey) {
        for (let i = tops.length - 1; i >= 0; i--)
          if (tops[i] < y - 8) {
            t = tops[i];
            break;
          }
      } else {
        for (let i = 0; i < tops.length; i++)
          if (tops[i] > y + 8) {
            t = tops[i];
            break;
          }
      }
      if (t !== null) go(t);
    };

    document.addEventListener("click", onClick);
    document.addEventListener("keydown", onKey);

    const rv = Array.from(document.querySelectorAll<HTMLElement>(".rv"));
    let io: IntersectionObserver | null = null;
    if ("IntersectionObserver" in window && !reduce) {
      io = new IntersectionObserver(
        (es) => {
          for (const en of es)
            if (en.isIntersecting) {
              en.target.classList.add("on");
              io?.unobserve(en.target);
            }
        },
        { threshold: 0.12, rootMargin: "0px 0px -6% 0px" },
      );
      rv.forEach((el) => io!.observe(el));
    } else rv.forEach((el) => el.classList.add("on"));

    return () => {
      document.removeEventListener("click", onClick);
      document.removeEventListener("keydown", onKey);
      io?.disconnect();
    };
  }, []);
  return null;
}
