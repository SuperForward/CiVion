"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { macro } from "@/lib/api";
import { fmtPeriod } from "@/lib/format";
import { FRESH_LABEL, freshOf, shortName } from "@/lib/market";
import { useAsync } from "@/lib/useAsync";
import { ForecastView } from "@/components/market/ForecastView";
import { ScenarioView } from "@/components/market/ScenarioView";
import { Chip, EmptyState, ErrorState, PageHeader, Skeleton } from "@/components/ui/primitives";

export default function TargetPage() {
  const { target: id } = useParams<{ target: string }>();
  const q = useAsync((s) => macro.targets(s), []);
  const t = q.data?.items.find((x) => x.id === id);

  return (
    <>
      <nav aria-label="Навигация по разделу" className="mb-5 text-[14px]">
        <Link href="/app/market" className="text-ink2 hover:text-ink">
          ← Рынок и макро
        </Link>
      </nav>
      {q.loading && !q.data ? (
        <div className="grid gap-4" role="status" aria-label="Загрузка">
          <Skeleton className="h-10 w-2/3" />
          <Skeleton className="h-[420px] w-full" />
        </div>
      ) : q.error || !q.data ? (
        <ErrorState message={q.error?.message} onRetry={q.reload} />
      ) : !t ? (
        <EmptyState title="Такого показателя нет">Проверьте адрес или вернитесь к списку показателей.</EmptyState>
      ) : (
        <>
          <PageHeader
            eyebrow={t.kind === "scenario" ? "Сценарии" : "Прогноз"}
            title={shortName(t.name)}
            lead={t.enabled ? undefined : "Этот показатель пока недоступен."}
            actions={
              t.enabled ? (
                <>
                  <Chip tone={freshOf(t) === "fresh" ? "gain" : freshOf(t) === "late" ? "warn" : "neutral"}>{FRESH_LABEL[freshOf(t)]}</Chip>
                  <Chip>Данные за {fmtPeriod(t.last_period, t.freq === "D")}</Chip>
                </>
              ) : (
                <Chip>скоро</Chip>
              )
            }
          />
          {!t.enabled ? (
            <EmptyState title="Скоро" stage={t.name}>
              {t.reason}
            </EmptyState>
          ) : t.kind === "scenario" ? (
            <ScenarioView target={t} />
          ) : (
            <ForecastView target={t} />
          )}
        </>
      )}
    </>
  );
}
