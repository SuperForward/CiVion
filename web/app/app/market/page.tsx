"use client";

import { macro } from "@/lib/api";
import { groupTargets } from "@/lib/market";
import { useAsync } from "@/lib/useAsync";
import { TargetCard } from "@/components/market/TargetCard";
import { ErrorState, PageHeader, Skeleton } from "@/components/ui/primitives";

function Loading() {
  return (
    <div className="grid gap-10" role="status" aria-label="Загрузка показателей">
      {[0, 1].map((i) => (
        <div key={i} className="grid gap-4">
          <Skeleton className="h-7 w-40" />
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {[0, 1, 2].map((j) => (
              <Skeleton key={j} className="h-36" />
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}

export default function MarketPage() {
  const q = useAsync((s) => macro.targets(s), []);
  const groups = q.data ? groupTargets(q.data.items) : [];
  return (
    <>
      <PageHeader
        eyebrow="Экономика"
        title="Рынок и макро"
        lead="Инфляция, ставка, курсы, зарплаты и спрос: последние данные, прогноз с интервалом и честная оценка точности."
      />
      {q.loading && !q.data ? (
        <Loading />
      ) : q.error || !q.data ? (
        <ErrorState message={q.error?.message} onRetry={q.reload} />
      ) : (
        <div className="grid gap-12">
          {groups.map((g) => (
            <section key={g.id} aria-labelledby={`g-${g.id}`}>
              <div className="mb-4 flex flex-wrap items-baseline gap-x-4 gap-y-1">
                <h2 id={`g-${g.id}`} className="text-[24px] tracking-[-0.02em]">
                  {g.title}
                </h2>
                <p className="text-[15px] text-ink3">{g.lead}</p>
              </div>
              <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
                {g.items.map((t) => (
                  <TargetCard key={t.id} t={t} />
                ))}
              </div>
            </section>
          ))}
        </div>
      )}
    </>
  );
}
