"use client";

import Link from "next/link";
import { macro, type MacroTarget } from "@/lib/api";
import { fmtDate, fmtNum, fmtPeriod, fmtSigned } from "@/lib/format";
import { FRESH_LABEL, freshOf, isPercentUnit, shortName } from "@/lib/market";
import { useAsync } from "@/lib/useAsync";
import { Chip, Skeleton } from "@/components/ui/primitives";

function FreshBadge({ t }: { t: MacroTarget }) {
  const f = freshOf(t);
  const tone = f === "fresh" ? "gain" : f === "late" ? "warn" : "neutral";
  return (
    <Chip tone={tone} title={t.next_expected_at ? `Следующий выпуск ожидается ${fmtDate(t.next_expected_at)}` : undefined}>
      <span aria-hidden="true" className="inline-block h-1.5 w-1.5 rounded-full bg-current" />
      {FRESH_LABEL[f]}
    </Chip>
  );
}

/** Последнее значение и изменение: для национальных рядов – из истории прогноза, для сценарных – из сценариев. */
function Value({ t }: { t: MacroTarget }) {
  const daily = t.freq === "D";
  const q = useAsync(async (s) => {
    if (t.kind === "scenario") {
      const sc = await macro.scenarios(t.id, s);
      const pts = Object.values(sc.scenarios).flatMap((x) => x.points.map((p) => p.value ?? NaN)).filter((v) => !Number.isNaN(v));
      return { last: sc.last_value, prev: null as number | null, lo: pts.length ? Math.min(...pts) : null, hi: pts.length ? Math.max(...pts) : null, period: sc.last_date };
    }
    const f = await macro.forecast(t.id, undefined, s);
    const h = f.history.filter((p) => p.value !== null);
    const last = h.at(-1);
    const prev = h.at(-2);
    return { last: last?.value ?? null, prev: prev?.value ?? null, lo: null, hi: null, period: last?.period ?? null };
  }, [t.id]);

  if (q.loading) return <Skeleton className="h-9 w-32" />;
  if (q.error || !q.data || q.data.last === null) return <div className="text-[14px] text-ink3">значение недоступно</div>;
  const { last, prev, lo, hi, period } = q.data;
  let change: string | null = null;
  if (prev !== null && last !== null) {
    change = isPercentUnit(t.unit) || prev === 0 ? `${fmtSigned(last - prev, 2)} п.п. к пред. периоду` : `${fmtSigned(((last - prev) / Math.abs(prev)) * 100, 1)}% к пред. периоду`;
  }
  return (
    <div className="grid gap-0.5">
      <div className="flex items-baseline gap-2">
        <span className="text-[30px] leading-none tracking-[-0.02em] tabular-nums">{fmtNum(last, 2)}</span>
        <span className="text-[13px] text-ink3">{t.unit}</span>
      </div>
      <div className="text-[13px] text-ink2">
        {change ?? (lo !== null && hi !== null ? `сценарии на год: ${fmtNum(lo, 1)} – ${fmtNum(hi, 1)}` : null)}
        {period && <span className="text-ink3"> · {fmtPeriod(period, daily)}</span>}
      </div>
    </div>
  );
}

export function TargetCard({ t }: { t: MacroTarget }) {
  if (!t.enabled) {
    return (
      <article className="grid content-start gap-3 rounded-card border border-dashed border-line bg-glass2 p-5" aria-label={`${shortName(t.name)}, скоро`}>
        <div className="flex items-start justify-between gap-3">
          <h3 className="text-[17px] leading-snug text-ink2">{shortName(t.name)}</h3>
          <Chip>скоро</Chip>
        </div>
        <p className="text-[14px] leading-snug text-ink3">{t.reason}</p>
      </article>
    );
  }
  const regional = t.level === "region";
  const note =
    t.kind === "scenario"
      ? "Сценарии на 12 месяцев"
      : regional
        ? `${t.entities ?? "—"} регионов · данные за ${fmtPeriod(t.last_period)}`
        : null;
  return (
    <Link
      href={`/app/market/${t.id}`}
      prefetch={false}
      data-testid={`target-${t.id}`}
      className="group grid content-start gap-4 rounded-card border border-line bg-glass p-5 transition-colors hover:bg-glass3"
    >
      <div className="flex items-start justify-between gap-3">
        <h3 className="text-[17px] leading-snug">{shortName(t.name)}</h3>
        <FreshBadge t={t} />
      </div>
      {regional && t.kind !== "scenario" ? (
        <div className="grid gap-0.5">
          <div className="text-[18px]">Выберите регион</div>
          <div className="text-[13px] text-ink2">{note}</div>
        </div>
      ) : (
        <Value t={t} />
      )}
      <div className="flex items-center justify-between gap-3 text-[13px] text-ink3">
        <span className="truncate">Источник: {t.source}</span>
        <span aria-hidden="true" className="shrink-0 text-ink2 transition-transform group-hover:translate-x-0.5">
          →
        </span>
      </div>
    </Link>
  );
}
