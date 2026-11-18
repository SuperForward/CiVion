"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { useBusiness } from "./BusinessProvider";

/** Переключатель бизнесов в верхней панели: свои бизнесы, добавление нового и демо (только чтение). */
export function BusinessSwitcher() {
  const { businesses, current, loading, select, openDemo } = useBusiness();
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onDoc);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDoc);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const demo = async () => {
    setBusy(true);
    setErr(null);
    try {
      await openDemo();
      setOpen(false);
      router.push("/app");
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Не удалось открыть демо");
    } finally {
      setBusy(false);
    }
  };

  const label = loading ? "Загрузка…" : (current?.name ?? "Добавить бизнес");

  return (
    <div className="relative" ref={ref}>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="listbox"
        aria-expanded={open}
        data-testid="business-switcher"
        className="flex h-10 max-w-[220px] items-center gap-2 rounded-lg border border-line px-3 text-[14px] text-ink hover:bg-glass sm:max-w-[320px]"
      >
        <span className="truncate">{label}</span>
        {current?.is_demo && <span className="rounded-full bg-glass3 px-2 py-0.5 text-[11px] text-ink2">демо</span>}
        <svg viewBox="0 0 24 24" className="h-4 w-4 shrink-0 text-ink3" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
          <path d="M6 9l6 6 6-6" />
        </svg>
      </button>
      {open && (
        <div className="absolute left-0 top-12 z-30 w-72 rounded-card border border-line bg-surface p-2 shadow-[var(--shadow)]">
          {businesses.length > 0 && (
            <ul role="listbox" aria-label="Мои бизнесы" className="mb-1 grid gap-0.5">
              {businesses.map((b) => (
                <li key={b.id} role="option" aria-selected={current?.id === b.id}>
                  <button
                    type="button"
                    onClick={() => {
                      select(b.id);
                      setOpen(false);
                    }}
                    className={`block w-full truncate rounded-lg px-3 py-2.5 text-left text-[15px] hover:bg-glass ${current?.id === b.id ? "bg-glass3 text-ink" : "text-ink2"}`}
                  >
                    {b.name}
                  </button>
                </li>
              ))}
            </ul>
          )}
          <Link
            href="/app/onboarding?new=1"
            prefetch={false}
            onClick={() => setOpen(false)}
            className="block rounded-lg px-3 py-2.5 text-[15px] text-ink2 hover:bg-glass hover:text-ink"
          >
            + Добавить бизнес
          </Link>
          <button
            type="button"
            onClick={demo}
            disabled={busy}
            data-testid="open-demo"
            className="block w-full rounded-lg px-3 py-2.5 text-left text-[15px] text-ink2 hover:bg-glass hover:text-ink disabled:opacity-60"
          >
            {busy ? "Готовим демо…" : "Посмотреть демо"}
          </button>
          {err && <p role="alert" className="px-3 py-2 text-[13px] text-loss">{err}</p>}
        </div>
      )}
    </div>
  );
}
