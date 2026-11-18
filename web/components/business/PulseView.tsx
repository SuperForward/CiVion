"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { effectLabel, type PlanAction } from "@/lib/advice";
import { biz, fmtMln, fmtRub, type Pulse } from "@/lib/business";
import type { EventCard } from "@/lib/events";
import { fmtDate, fmtPeriod } from "@/lib/format";
import { useAsync } from "@/lib/useAsync";
import { useBusiness } from "@/components/app/BusinessProvider";
import { Button } from "@/components/ui/Button";
import { Chip, EmptyState, ErrorState, GlassCard, PageHeader, Skeleton, StatTile } from "@/components/ui/primitives";
import { FanChart, Legend } from "./charts";
import { SeasonSources, SeasonStrip } from "@/components/niches/SeasonStrip";
import { ReadOnlyNote } from "./DataView";
import { EventCardView } from "./EventsPage";

const MONTHS_PREP = ["январе", "феврале", "марте", "апреле", "мае", "июне", "июле", "августе", "сентябре", "октябре", "ноябре", "декабре"];
function monthIn(iso: string): string {
  const [y, m] = iso.split("-").map(Number);
  return `${MONTHS_PREP[m - 1]} ${y}`;
}

export function PulseView() {
  const { current, loading, openDemo } = useBusiness();
  const id = current?.id;
  const pulse = useAsync((s) => (id ? biz.pulse(id, s) : Promise.resolve(null)), [id]);
  const [demoBusy, setDemoBusy] = useState(false);

  const updating = pulse.data?.updating;
  const reload = pulse.reload;
  useEffect(() => {
    if (!updating) return;
    const t = setInterval(reload, 2500);
    return () => clearInterval(t);
  }, [updating, reload]);

  if (loading) return <Skeleton className="h-64 w-full" />;
  if (!current)
    return (
      <>
        <PageHeader eyebrow="Главная" title="Пульс бизнеса" lead="Риск кассового разрыва, прогноз выручки и главные факторы в рублях." />
        <EmptyState
          title="Расскажите о бизнесе – и здесь появится сводка"
          action={
            <div className="flex flex-wrap justify-center gap-2">
              <Button href="/app/onboarding" variant="solid" size="sm">Заполнить анкету</Button>
              <Button
                variant="ghost"
                size="sm"
                disabled={demoBusy}
                onClick={async () => {
                  setDemoBusy(true);
                  try {
                    await openDemo();
                  } finally {
                    setDemoBusy(false);
                  }
                }}
              >
                {demoBusy ? "Готовим демо…" : "Посмотреть демо"}
              </Button>
            </div>
          }
        >
          Пять коротких шагов: описание, город, закупки, затраты и файлы. Любой шаг можно пропустить. Или откройте демо с придуманными данными цветочного магазина.
        </EmptyState>
      </>
    );

  return (
    <>
      <PageHeader eyebrow={current.name} title="Пульс бизнеса" lead="Что может случиться с деньгами, сколько это в рублях и что с этим делать." />
      {current.read_only && <ReadOnlyNote />}
      {pulse.loading && !pulse.data ? (
        <div className="grid gap-4"><Skeleton className="h-40 w-full" /><Skeleton className="h-72 w-full" /></div>
      ) : pulse.error || !pulse.data ? (
        <ErrorState message={pulse.error?.message} onRetry={pulse.reload} />
      ) : (
        <Body p={pulse.data} />
      )}
    </>
  );
}

function Body({ p }: { p: Pulse }) {
  const fc = p.forecast;
  const rev = fc.forecasts.revenue;
  return (
    <div className="grid gap-6">
      {p.headlines.length > 0 && (
        <GlassCard as="section">
          <h2 className="mb-3 text-[20px]">Главное сейчас</h2>
          <ul className="grid gap-3" data-testid="headlines">
            {p.headlines.map((h, i) => (
              <li key={i} className="max-w-3xl text-[16px] leading-relaxed">{h}</li>
            ))}
          </ul>
        </GlassCard>
      )}

      <WeekActions items={p.actions ?? []} />

      <WeekEvents items={p.events ?? []} />

      <div className="grid gap-6 lg:grid-cols-3">
        <CashCard p={p} />
        <div className="lg:col-span-2">
          <GlassCard as="section" className="h-full">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-[20px]">Выручка: прогноз с коридором</h2>
              {p.updating && <Chip tone="warn">пересчитываем…</Chip>}
            </div>
            {rev ? (
              <RevenueBlock p={p} />
            ) : (
              <div className="grid gap-3 text-ink2" data-testid="no-forecast">
                <p>{fc.reason ?? "Прогноз ещё не построен."}</p>
                <div><Button href="/app/data" variant="solid" size="sm">Загрузить продажи</Button></div>
              </div>
            )}
          </GlassCard>
        </div>
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <FactorsCard p={p} />
        </div>
        <FreshnessCard p={p} />
      </div>
    </div>
  );
}

function WeekActions({ items }: { items: PlanAction[] }) {
  if (items.length === 0) return null;
  return (
    <GlassCard as="section">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-[20px]">3 главных действия недели</h2>
        <Button href="/app/plan" variant="ghost" size="sm">Весь план</Button>
      </div>
      <ol className="grid gap-3 lg:grid-cols-3" data-testid="pulse-actions">
        {items.map((a, i) => (
          <li key={a.id} className="grid content-start gap-2 rounded-[10px] border border-line bg-surface2 p-4" data-testid="pulse-action">
            <div className="flex items-center gap-2 text-[13px] text-ink3">
              <span className="grid h-6 w-6 place-items-center rounded-full bg-glass3 text-ink">{i + 1}</span>
              <span>{a.category}</span>
              <span className="ml-auto">{a.urgency}</span>
            </div>
            <div className="text-[16px] leading-snug">{a.title}</div>
            <div className="text-[14px] tabular-nums text-ink2">{effectLabel(a)}</div>
          </li>
        ))}
      </ol>
    </GlassCard>
  );
}

function WeekEvents({ items }: { items: EventCard[] }) {
  if (items.length === 0) return null;
  return (
    <GlassCard as="section">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-[20px]">События недели для вас</h2>
        <Button href="/app/events" variant="ghost" size="sm">Вся лента</Button>
      </div>
      <div className="grid gap-4 lg:grid-cols-3" data-testid="pulse-events">
        {items.map((e) => (
          <EventCardView key={e.id} e={e} compact />
        ))}
      </div>
    </GlassCard>
  );
}

function CashCard({ p }: { p: Pulse }) {
  const c = p.cashflow;
  const fan = c.fan;
  const pts = useMemo(
    () => (c.available && c.months && fan ? c.months.map((m, i) => ({ period: m, p10: fan.p10[i], p50: fan.p50[i], p90: fan.p90[i] })) : []),
    [c, fan],
  );
  if (!c.available || !c.prob_gap)
    return (
      <GlassCard as="section">
        <h2 className="mb-2 text-[20px]">Риск кассового разрыва</h2>
        <p className="text-ink2" data-testid="cash-missing">
          {c.reason ?? "Денежный поток пока не посчитан."}
        </p>
        <div className="mt-4"><Button href="/app/data" variant="solid" size="sm">Загрузить выписку</Button></div>
      </GlassCard>
    );
  const p6 = c.prob_gap["6"] ?? 0;
  const tone = p6 >= 0.25 ? "text-loss" : p6 >= 0.05 ? "text-warn" : "text-gain";
  return (
    <GlassCard as="section">
      <h2 className="mb-1 text-[20px]">Риск кассового разрыва</h2>
      <p className="text-[13px] text-ink3">Вероятность, что деньги на счёте закончатся (2 000 сценариев)</p>
      <div className={`mt-3 text-[56px] font-normal leading-none tracking-[-0.03em] tabular-nums ${tone}`} data-testid="cash-risk">
        {Math.round(p6 * 100)}%
      </div>
      <p className="mt-1 text-[14px] text-ink2">в ближайшие 6 месяцев</p>
      <div className="mt-4 grid grid-cols-3 gap-2 text-center">
        {(["3", "6", "12"] as const).map((k) => (
          <div key={k} className="rounded-lg bg-glass2 px-2 py-2">
            <div className="text-[18px] tabular-nums">{Math.round((c.prob_gap?.[k] ?? 0) * 100)}%</div>
            <div className="text-[12px] text-ink3">за {k} мес.</div>
          </div>
        ))}
      </div>
      <p className="mt-4 text-[14px] leading-snug text-ink2" data-testid="cash-month">
        {c.first_negative_p10
          ? <>При неблагоприятном развитии (P10) деньги закончатся в <b className="font-medium text-ink">{monthIn(c.first_negative_p10)}</b>; не хватит до {fmtRub(c.shortfall_p10)}.</>
          : "Даже при неблагоприятном развитии остаток за 12 месяцев не уходит ниже нуля."}
      </p>
      <div className="mt-2">
        <FanChart forecast={pts} height={170} zeroLine label="Остаток денег на счёте: веер сценариев" forecastName="Остаток (P50)" testId="cash-chart" />
        <Legend cash />
      </div>
    </GlassCard>
  );
}

function RevenueBlock({ p }: { p: Pulse }) {
  const fc = p.forecast;
  const rev = fc.forecasts.revenue;
  const hist = fc.history.slice(-12);
  const first3 = rev.points.slice(0, 3);
  const sum50 = first3.reduce((a, x) => a + x.p50, 0);
  const sum10 = first3.reduce((a, x) => a + x.p10, 0);
  const sum90 = first3.reduce((a, x) => a + x.p90, 0);
  return (
    <div className="grid gap-4">
      <div className="grid gap-3 sm:grid-cols-3">
        <StatTile label="Выручка за 3 мес. (P50)" value={<span data-testid="rev-3m">{fmtMln(sum50)}</span>} hint={`коридор ${fmtMln(sum10)} – ${fmtMln(sum90)}`} />
        <StatTile label="Через месяц" value={fmtMln(rev.points[0]?.p50)} hint={fmtPeriod(rev.points[0]?.period)} />
        <StatTile label="История в основе прогноза" value={`${fc.history_months} мес.`} hint={rev.interval_method === "backtest" ? "коридор по проверке на ваших данных" : "коридор по правилу: данных мало"} />
      </div>
      <FanChart history={hist} forecast={rev.points} height={240} label="Выручка: факт и прогноз с коридором P10–P90" testId="pulse-chart" />
      <Legend />
      <p className="text-[13px] leading-relaxed text-ink3">{fc.honesty}</p>
      {rev.seasonality && !rev.seasonality.flat && (
        <details className="rounded-lg border border-line/60 bg-glass2 px-4 py-3" data-testid="pulse-season">
          <summary className="cursor-pointer text-[14px] text-ink2">
            Сезонность ниши: пики – {rev.seasonality.peak_months.map((x) => ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"][x - 1]).join(", ") || "нет"}; на чём основана
          </summary>
          <div className="mt-3 grid gap-3">
            <SeasonStrip s={rev.seasonality} testId="pulse-season-strip" />
            <SeasonSources s={rev.seasonality} />
          </div>
        </details>
      )}
    </div>
  );
}

function FactorsCard({ p }: { p: Pulse }) {
  return (
    <GlassCard as="section" className="h-full">
      <h2 className="mb-1 text-[20px]">Три главных фактора в рублях</h2>
      <p className="mb-4 text-[13px] text-ink3">Эффект на маржу за 12 месяцев, самый неблагоприятный сценарий и базовый</p>
      {p.top_factors.length === 0 ? (
        <p className="text-ink2">
          Факторы появятся, когда будет прогноз выручки. {p.sensitivity_notes?.[0]}
        </p>
      ) : (
        <ol className="grid gap-4" data-testid="top-factors">
          {p.top_factors.map((f, i) => (
            <li key={f.id} className="grid gap-1 border-b border-line/60 pb-4 last:border-0 last:pb-0">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <span className="text-[16px]">{i + 1}. {f.name}</span>
                <span className={`text-[20px] tabular-nums ${f.worst < 0 ? "text-loss" : "text-gain"}`}>
                  {fmtRub(f.worst < 0 ? f.worst : f.effect_base, true)}
                </span>
              </div>
              <div className="text-[13px] text-ink3">базовый сценарий: {fmtRub(f.effect_base, true)}</div>
              {f.headline && <p className="text-[14px] leading-snug text-ink2">{f.headline}</p>}
            </li>
          ))}
        </ol>
      )}
      <div className="mt-4"><Button href="/app/forecast" variant="ghost" size="sm">Что если: курс и ставка</Button></div>
    </GlassCard>
  );
}

const KIND_LABEL: Record<string, string> = { sales: "продажи", purchases: "закупки", expenses: "расходы", staff: "штат", bank_statement: "выписка", ofd: "чеки ОФД" };

function FreshnessCard({ p }: { p: Pulse }) {
  const f = p.freshness;
  const kinds = Object.entries(f.uploads).map(([k, n]) => `${KIND_LABEL[k] ?? k}: ${n}`).join(", ");
  return (
    <GlassCard as="section" className="h-full">
      <h2 className="mb-3 text-[20px]">Свежесть данных</h2>
      <dl className="grid gap-2 text-[14px]">
        <div className="flex justify-between gap-3"><dt className="text-ink3">Данные до</dt><dd data-testid="last-month">{f.last_data_month ? fmtPeriod(f.last_data_month) : "нет"}</dd></div>
        <div className="flex justify-between gap-3"><dt className="text-ink3">Месяцев истории</dt><dd>{f.history_months}</dd></div>
        <div className="flex justify-between gap-3"><dt className="text-ink3">Остаток на счёте</dt><dd>{f.cash_balance_at ? `на ${fmtDate(f.cash_balance_at)}` : "не указан"}</dd></div>
        <div className="flex justify-between gap-3"><dt className="text-ink3">Файлы</dt><dd className="text-right">{kinds || "нет"}</dd></div>
      </dl>
      {p.missing.length > 0 && (
        <>
          <h3 className="mb-2 mt-5 text-[16px]">Чего не хватает</h3>
          <ul className="grid gap-2 text-[14px]" data-testid="missing">
            {p.missing.map((m) => (
              <li key={m.id}>
                <Link href={m.href} prefetch={false} className="text-ink2 underline underline-offset-2 hover:text-ink">{m.text}</Link>
              </li>
            ))}
          </ul>
        </>
      )}
    </GlassCard>
  );
}
