"use client";

import Link from "next/link";
import { useState } from "react";
import { fmtDate } from "@/lib/format";
import { notifications } from "@/lib/stage10";
import { useAsync } from "@/lib/useAsync";
import { Button } from "@/components/ui/Button";
import { Chip, EmptyState, ErrorState, GlassCard, PageHeader, SkeletonText } from "@/components/ui/primitives";
import { refreshUnread } from "@/components/stage10/bell";

const PAGE = 20;
const SEV: Record<string, { label: string; tone: "loss" | "warn" | "neutral" }> = {
  high: { label: "Важно", tone: "loss" },
  warn: { label: "Внимание", tone: "warn" },
  info: { label: "К сведению", tone: "neutral" },
};

export function NotificationsPage() {
  const [kind, setKind] = useState<string>("");
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [page, setPage] = useState(0);
  const q = useAsync((s) => notifications.list({ kind: kind || undefined, unread: unreadOnly, offset: page * PAGE, limit: PAGE }, s), [kind, unreadOnly, page]);
  const [busy, setBusy] = useState(false);

  async function open(id: number, read: boolean) {
    if (read) return;
    await notifications.read(id).catch(() => null);
    q.reload();
    refreshUnread();
  }
  async function readAll() {
    setBusy(true);
    try {
      await notifications.readAll(kind || undefined);
      q.reload();
      refreshUnread();
    } finally {
      setBusy(false);
    }
  }
  const d = q.data;
  const kinds = d?.kinds ?? { advice: "Рекомендации", event: "События", tax: "Налоги" };
  return (
    <>
      <PageHeader
        eyebrow="Сигналы"
        title="Уведомления"
        lead="Важные изменения по вашему бизнесу: события, налоги, аналитические сигналы. Каналы и частоту можно настроить."
        actions={
          <>
            <Button variant="ghost" size="sm" onClick={readAll} disabled={busy || !d || d.unread === 0} data-testid="read-all">
              Отметить всё прочитанным
            </Button>
            <Button variant="ghost" size="sm" href="/app/settings#notifications">
              Настроить
            </Button>
          </>
        }
      />
      <div className="mb-5 flex flex-wrap items-center gap-2" role="group" aria-label="Фильтры">
        <Chip active={kind === ""} onClick={() => { setKind(""); setPage(0); }}>Все</Chip>
        {Object.entries(kinds).map(([k, name]) => (
          <Chip key={k} active={kind === k} onClick={() => { setKind(k); setPage(0); }}>{name}</Chip>
        ))}
        <span className="mx-1 h-5 w-px bg-line" aria-hidden="true" />
        <Chip active={unreadOnly} onClick={() => { setUnreadOnly((v) => !v); setPage(0); }}>Только непрочитанные{d ? ` (${d.unread})` : ""}</Chip>
      </div>
      {q.loading && !d ? (
        <SkeletonText lines={5} />
      ) : q.error ? (
        <ErrorState message={q.error.message} onRetry={q.reload} />
      ) : d && d.items.length === 0 ? (
        <EmptyState title={unreadOnly || kind ? "Ничего не найдено" : "Новых уведомлений нет"}>
          Когда появятся важные события, налоговые сигналы или срочные рекомендации, они придут сюда, а при желании – на почту и в Telegram.
        </EmptyState>
      ) : (
        <ul className="grid gap-3" data-testid="notice-list">
          {d?.items.map((n) => (
            <li key={n.id}>
              <GlassCard as="article" className={n.read ? "opacity-70" : "border-l-2 !border-l-cyan"}>
                <div className="mb-1.5 flex flex-wrap items-center gap-2 text-[13px] text-ink3">
                  <Chip tone={SEV[n.severity]?.tone ?? "neutral"}>{SEV[n.severity]?.label ?? n.severity}</Chip>
                  <span>{kinds[n.group] ?? n.group}</span>
                  <span>·</span>
                  <span>{n.business}</span>
                  <span>·</span>
                  <time dateTime={n.created_at ?? undefined}>{fmtDate(n.created_at?.slice(0, 10))}</time>
                  {!n.read && <span className="rounded-full bg-cyan px-2 text-[11px] text-black">новое</span>}
                </div>
                <h2 className="text-[18px] leading-snug">{n.title}</h2>
                {n.body && <p className="mt-1 text-[15px] leading-relaxed text-ink2">{n.body}</p>}
                {n.amount_rub != null && <p className="mt-1 text-[14px] text-ink2">Оценка эффекта: около {Math.round(n.amount_rub).toLocaleString("ru-RU")} ₽</p>}
                {n.action && <p className="mt-1 text-[14px] text-ink2">{n.action}</p>}
                <div className="mt-3 flex flex-wrap gap-2">
                  {!n.read && (
                    <button type="button" className="btn btn-ghost btn-sm" onClick={() => open(n.id, n.read)}>
                      Прочитано
                    </button>
                  )}
                  <Link className="btn btn-ghost btn-sm" href={n.group === "event" ? "/app/events" : n.group === "tax" ? "/app/taxes" : "/app/plan"} onClick={() => open(n.id, n.read)}>
                    Открыть раздел
                  </Link>
                </div>
              </GlassCard>
            </li>
          ))}
        </ul>
      )}
      {d && d.total > PAGE && (
        <div className="mt-6 flex items-center gap-3">
          <button type="button" className="btn btn-ghost btn-sm" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>Назад</button>
          <span className="text-[14px] text-ink3">Стр. {page + 1} из {Math.ceil(d.total / PAGE)}</span>
          <button type="button" className="btn btn-ghost btn-sm" disabled={(page + 1) * PAGE >= d.total} onClick={() => setPage((p) => p + 1)}>Далее</button>
        </div>
      )}
    </>
  );
}
