"use client";

import { useState } from "react";
import { REVIEW_STATUS, taxes, type Review } from "@/lib/taxes";
import { fmtDate } from "@/lib/format";
import { useAsync } from "@/lib/useAsync";
import { Button } from "@/components/ui/Button";
import { Chip, ErrorState, GlassCard, Skeleton } from "@/components/ui/primitives";

const STATUSES = ["new", "reviewed", "applied", "ignored"] as const;

/** Очередь изменений Налогового кодекса: законы (pravo.gov.ru) и законопроекты (СОЗД). Правила правит человек. */
export function AdminTaxReviews() {
  const [filter, setFilter] = useState<string>("new");
  const q = useAsync((s) => taxes.reviews(filter === "all" ? undefined : filter, s), [filter]);
  const [busy, setBusy] = useState<number | null>(null);
  const [msg, setMsg] = useState<string | null>(null);

  async function mark(r: Review, status: string) {
    setBusy(r.id);
    try {
      await taxes.review(r.id, { status });
      q.reload();
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "Не удалось сохранить");
    } finally {
      setBusy(null);
    }
  }
  async function note(r: Review, text: string) {
    if (text === (r.note ?? "")) return;
    try {
      await taxes.review(r.id, { note: text });
      q.reload();
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "Не удалось сохранить заметку");
    }
  }
  async function sync() {
    try {
      await taxes.syncReviews();
      setMsg("Проверка поставлена в очередь: новые законы и законопроекты появятся через минуту.");
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "Не удалось поставить проверку");
    }
  }

  return (
    <GlassCard as="section" className="mt-8 grid gap-4" >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-[20px] tracking-[-0.02em]" data-testid="tax-reviews-title">Налоговые изменения</h2>
          <p className="text-[14px] text-ink2">
            Федеральные законы и законопроекты об изменении Налогового кодекса. Файлы правил (configs/tax_rules) меняет человек: отметьте, что сделано.
          </p>
        </div>
        <Button variant="ghost" size="sm" type="button" onClick={sync}>Проверить сейчас</Button>
      </div>
      <div className="flex flex-wrap gap-1.5" role="group" aria-label="Фильтр по статусу">
        <Chip active={filter === "all"} onClick={() => setFilter("all")}>все</Chip>
        {STATUSES.map((s) => (
          <Chip key={s} active={filter === s} onClick={() => setFilter(s)}>
            {REVIEW_STATUS[s]}
            {q.data ? ` · ${q.data.counts[s]}` : ""}
          </Chip>
        ))}
      </div>
      {msg && <p role="status" className="text-[14px] text-ink2">{msg}</p>}
      {q.loading && !q.data ? (
        <Skeleton className="h-32 w-full" />
      ) : q.error || !q.data ? (
        <ErrorState message={q.error?.message} onRetry={q.reload} />
      ) : q.data.items.length === 0 ? (
        <p className="text-ink2">В этом списке пока ничего нет.</p>
      ) : (
        <ul className="grid gap-3" data-testid="tax-reviews">
          {q.data.items.map((r) => (
            <li key={r.id} className="grid gap-2 rounded-[10px] border border-line bg-surface2 p-4">
              <div className="flex flex-wrap items-center gap-2 text-[13px] text-ink3">
                <Chip>{r.kind === "law" ? "закон" : "законопроект"}</Chip>
                <span>{r.number}</span>
                <span>{fmtDate(r.published_on)}</span>
                <Chip tone={r.status === "new" ? "warn" : r.status === "applied" ? "gain" : "neutral"}>{REVIEW_STATUS[r.status]}</Chip>
                {r.reviewer && <span>{r.reviewer}</span>}
              </div>
              <a className="text-[15px] underline underline-offset-2" href={r.url ?? "#"} target="_blank" rel="noreferrer">
                {r.title}
              </a>
              <div className="flex flex-wrap items-center gap-2">
                {STATUSES.filter((s) => s !== r.status).map((s) => (
                  <Button key={s} variant="ghost" size="sm" type="button" disabled={busy === r.id} onClick={() => mark(r, s)}>
                    {REVIEW_STATUS[s]}
                  </Button>
                ))}
                <input
                  aria-label={`Заметка к ${r.number ?? r.ref}`}
                  defaultValue={r.note ?? ""}
                  onBlur={(e) => note(r, e.target.value)}
                  placeholder="заметка: что изменено в правилах"
                  className="min-w-[14rem] flex-1 rounded-lg border border-line bg-surface px-3 py-1.5 text-[14px] text-ink"
                />
              </div>
            </li>
          ))}
        </ul>
      )}
    </GlassCard>
  );
}
