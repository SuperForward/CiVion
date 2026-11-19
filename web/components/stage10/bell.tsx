"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { notifications } from "@/lib/stage10";

const EVENT = "civion-unread-refresh";
export function refreshUnread() {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(EVENT));
}

/** Колокольчик в верхней панели: число непрочитанных уведомлений, обновляется раз в минуту и после отметок. */
export function Bell() {
  const [n, setN] = useState(0);
  useEffect(() => {
    let alive = true;
    const load = () => notifications.unread().then((r) => alive && setN(r.unread), () => undefined);
    load();
    const t = setInterval(load, 60_000);
    window.addEventListener(EVENT, load);
    return () => {
      alive = false;
      clearInterval(t);
      window.removeEventListener(EVENT, load);
    };
  }, []);
  return (
    <Link
      href="/app/notifications"
      prefetch={false}
      aria-label={n ? `Уведомления: непрочитанных ${n}` : "Уведомления"}
      data-testid="bell"
      className="relative grid h-10 w-10 place-items-center rounded-lg text-ink2 hover:bg-glass"
    >
      <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M6 9a6 6 0 1112 0c0 5 2 6.5 2 6.5H4S6 14 6 9zM10 19a2 2 0 004 0" />
      </svg>
      {n > 0 && (
        <span data-testid="bell-count" className="absolute right-1 top-1 grid min-w-[18px] place-items-center rounded-full bg-loss px-1 text-[11px] font-medium leading-[18px] text-black">
          {n > 99 ? "99+" : n}
        </span>
      )}
    </Link>
  );
}
