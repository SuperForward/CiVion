"use client";

import { useEffect, useState } from "react";
import { useBusiness } from "@/components/app/BusinessProvider";
import { Button } from "@/components/ui/Button";
import { EmptyState, ErrorState, GlassCard, PageHeader, SkeletonText } from "@/components/ui/primitives";
import { fmtPeriod } from "@/lib/format";
import { reports } from "@/lib/stage10";
import { useAsync } from "@/lib/useAsync";

const STATUS: Record<string, string> = { queued: "Готовится", ready: "Готов", failed: "Не удалось" };

export function ReportsPage() {
  const { current, loading } = useBusiness();
  const bid = current?.id ?? null;
  const q = useAsync((s) => (bid && !current?.is_demo ? reports.list(bid, s) : Promise.resolve({ items: [] })), [bid]);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const pending = q.data?.items.some((r) => r.status === "queued");

  useEffect(() => {
    if (!pending) return;
    const t = setInterval(q.reload, 3000);
    return () => clearInterval(t);
  }, [pending, q.reload]);

  async function order() {
    if (!bid) return;
    setBusy(true);
    setMsg(null);
    try {
      await reports.create(bid);
      q.reload();
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "Не удалось заказать отчёт");
    } finally {
      setBusy(false);
    }
  }

  const header = (
    <PageHeader
      eyebrow="Документы"
      title="Отчёты"
      lead="Ежемесячный консультационный отчёт в PDF: итоги в рублях, прогноз, риски, ниша, налоги, план действий. Его можно показать банку, партнёру или инвестору."
      actions={
        <Button variant="solid" size="sm" onClick={order} disabled={busy || !bid || !!current?.is_demo || !!pending} data-testid="order-report">
          {pending ? "Отчёт готовится…" : "Заказать отчёт за этот месяц"}
        </Button>
      }
    />
  );
  if (loading)
    return (
      <>
        {header}
        <SkeletonText lines={4} />
      </>
    );
  if (!current)
    return (
      <>
        {header}
        <EmptyState title="Сначала создайте бизнес" action={<Button href="/app/onboarding" variant="solid" size="sm">Заполнить анкету</Button>}>
          Отчёт собирается по данным вашего бизнеса.
        </EmptyState>
      </>
    );
  if (current.is_demo)
    return (
      <>
        {header}
        <EmptyState title="Для демо-бизнеса отчёты недоступны">
          Создайте свой бизнес и загрузите продажи: отчёт соберётся по вашим данным.
        </EmptyState>
      </>
    );
  return (
    <>
      {header}
      {msg && (
        <p role="alert" className="mb-4 text-[14px] text-loss">
          {msg}
        </p>
      )}
      {q.loading && !q.data ? (
        <SkeletonText lines={4} />
      ) : q.error ? (
        <ErrorState message={q.error.message} onRetry={q.reload} />
      ) : q.data && q.data.items.length === 0 ? (
        <EmptyState title="Отчётов пока нет">
          Первый отчёт соберётся автоматически в начале месяца, а сейчас его можно заказать вручную: это займёт около минуты.
        </EmptyState>
      ) : (
        <ul className="grid gap-3" data-testid="report-list">
          {q.data?.items.map((r) => (
            <li key={r.id}>
              <GlassCard className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <div className="text-[18px]">Отчёт за {fmtPeriod(r.period)}</div>
                  <div className="text-[14px] text-ink3">
                    {STATUS[r.status] ?? r.status}
                    {r.pages ? ` · ${r.pages} стр.` : ""}
                    {r.size_bytes ? ` · ${(r.size_bytes / 1024).toFixed(0)} КБ` : ""}
                    {r.status === "failed" && r.error ? ` · ${r.error}` : ""}
                  </div>
                </div>
                {r.status === "ready" && (
                  <a className="btn btn-ghost btn-sm" href={reports.url(r.id)} download data-testid="report-download">
                    Скачать PDF
                  </a>
                )}
              </GlassCard>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
