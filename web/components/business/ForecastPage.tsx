"use client";

import { useEffect, useMemo, useState } from "react";
import { biz, fmtMln, fmtRub, type BizForecast, type Sensitivity } from "@/lib/business";
import { fmtNum, fmtPeriod } from "@/lib/format";
import { useAsync } from "@/lib/useAsync";
import { useBusiness } from "@/components/app/BusinessProvider";
import { Button } from "@/components/ui/Button";
import { Chip, EmptyState, ErrorState, GlassCard, PageHeader, Skeleton, StatTile } from "@/components/ui/primitives";
import { FanChart, Legend } from "./charts";
import { SeasonSources, SeasonStrip } from "@/components/niches/SeasonStrip";
import { ReadOnlyNote } from "./DataView";

const HORIZONS = [1, 3, 6, 12] as const;
type WhatIf = { usd: number; cny: number; key_rate: number };

function useDebounced<T>(v: T, ms: number): T {
  const [d, setD] = useState(v);
  useEffect(() => {
    const t = setTimeout(() => setD(v), ms);
    return () => clearTimeout(t);
  }, [v, ms]);
  return d;
}

export function ForecastPage() {
  const { current, loading } = useBusiness();
  const id = current?.id;
  const f = useAsync((s) => (id ? biz.forecast(id, s) : Promise.resolve(null)), [id]);

  if (loading) return <Skeleton className="h-64 w-full" />;
  if (!current)
    return (
      <>
        <PageHeader eyebrow="Мой бизнес" title="Прогноз" lead="Прогноз выручки с честным коридором и сценарии «что если»." />
        <EmptyState title="Сначала создайте бизнес" action={<Button href="/app/onboarding" variant="solid" size="sm">Заполнить анкету</Button>}>
          Расскажите о бизнесе и загрузите продажи – прогноз появится здесь.
        </EmptyState>
      </>
    );
  return (
    <>
      <PageHeader eyebrow={current.name} title="Прогноз" lead="Выручка и валовая маржа на 1–12 месяцев с коридором P10–P90 и влияние курса и ставки на маржу." />
      {current.read_only && <ReadOnlyNote />}
      {f.loading && !f.data ? (
        <Skeleton className="h-96 w-full" />
      ) : f.error || !f.data ? (
        <ErrorState message={f.error?.message} onRetry={f.reload} />
      ) : !f.data.available ? (
        <EmptyState title="Прогноз пока не построен" action={<Button href="/app/data" variant="solid" size="sm">Загрузить продажи</Button>}>
          {f.data.reason}
        </EmptyState>
      ) : (
        <div className="grid gap-6">
          <ForecastBlock f={f.data} />
          <WhatIfBlock businessId={current.id} />
        </div>
      )}
    </>
  );
}

function ForecastBlock({ f }: { f: BizForecast }) {
  const [h, setH] = useState<number>(6);
  const [metric, setMetric] = useState<"revenue" | "gross_margin">("revenue");
  const m = f.forecasts[metric] ?? f.forecasts.revenue;
  const hist = metric === "gross_margin" ? f.history_margin : f.history;
  const pts = useMemo(() => m.points.slice(0, h), [m, h]);
  const last = pts.at(-1);
  const sum = pts.reduce((a, x) => a + x.p50, 0);
  const lastFact = hist.at(-1)?.value ?? null;
  return (
    <div className="grid gap-6">
      <div className="flex flex-wrap items-end gap-x-8 gap-y-4">
        <div className="grid gap-1.5">
          <span className="text-[13px] text-ink3" id="hz">Горизонт прогноза</span>
          <div className="flex gap-1.5" role="group" aria-labelledby="hz">
            {HORIZONS.map((x) => (
              <Chip key={x} active={h === x} onClick={() => setH(x)}>{x} мес.</Chip>
            ))}
          </div>
        </div>
        {f.forecasts.gross_margin && (
          <div className="grid gap-1.5">
            <span className="text-[13px] text-ink3" id="mt">Показатель</span>
            <div className="flex gap-1.5" role="group" aria-labelledby="mt">
              <Chip active={metric === "revenue"} onClick={() => setMetric("revenue")}>Выручка</Chip>
              <Chip active={metric === "gross_margin"} onClick={() => setMetric("gross_margin")}>Валовая маржа</Chip>
            </div>
          </div>
        )}
      </div>

      <div className="grid gap-4 sm:grid-cols-3">
        <StatTile label={`Последний месяц, ${fmtPeriod(hist.at(-1)?.period)}`} value={fmtMln(lastFact)} hint="факт" />
        <StatTile
          label={`Через ${h} мес., ${fmtPeriod(last?.period)}`}
          value={<span data-testid="fc-last">{fmtMln(last?.p50)}</span>}
          hint={`коридор ${fmtMln(last?.p10)} – ${fmtMln(last?.p90)}`}
        />
        <StatTile label={`Сумма за ${h} мес. (P50)`} value={fmtMln(sum)} hint={metric === "gross_margin" ? "валовая маржа" : "выручка"} />
      </div>

      <GlassCard as="section">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-[20px]">{metric === "gross_margin" ? "Валовая маржа" : "Выручка"}: факт и прогноз</h2>
          <Legend />
        </div>
        <FanChart history={hist} forecast={pts} height={380} label={`График: ${metric === "gross_margin" ? "валовая маржа" : "выручка"}, факт и прогноз`} testId="forecast-fan" />
      </GlassCard>

      {m.seasonality && (
        <GlassCard as="section">
          <h2 className="mb-1 text-[20px]">Сезонность вашей ниши</h2>
          <p className="mb-4 text-[13px] text-ink3">
            {m.seasonality.used_in_forecast === false
              ? "Этот прогноз строится по вашей истории (≥ 24 мес.), профиль ниши показан для сравнения."
              : "Профиль ниши и города заложен в прогноз: множитель выручки по месяцам, 1,00 – обычный месяц."}
          </p>
          <SeasonStrip s={m.seasonality} testId="forecast-season" />
          <div className="mt-4 border-t border-line/60 pt-3"><SeasonSources s={m.seasonality} /></div>
        </GlassCard>
      )}

      <GlassCard as="section">
        <h2 className="mb-2 text-[20px]">На чём основан прогноз</h2>
        <p className="mb-3 max-w-3xl text-[16px] leading-snug" data-testid="honesty">{f.honesty}</p>
        <ul className="grid gap-1.5 text-[14px] leading-relaxed text-ink2">
          {[...m.notes, ...f.data_notes].map((n, i) => (
            <li key={i}>• {n}</li>
          ))}
        </ul>
        <p className="mt-3 text-[12px] text-ink3">Версия расчёта: {m.run_id}.</p>
      </GlassCard>
    </div>
  );
}

function Slider({ id, label, unit, value, min, max, step, onChange }: { id: string; label: string; unit: string; value: number; min: number; max: number; step: number; onChange: (v: number) => void }) {
  return (
    <div className="grid gap-2">
      <div className="flex items-baseline justify-between gap-3">
        <label htmlFor={id} className="text-[15px]">{label}</label>
        <span className="text-[18px] tabular-nums" data-testid={`${id}-value`}>{fmtNum(value, 2)} {unit}</span>
      </div>
      <input
        id={id}
        data-testid={id}
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
        className="h-2 w-full cursor-pointer accent-[var(--cyan)]"
      />
      <div className="flex justify-between text-[12px] text-ink3"><span>{fmtNum(min, 0)}</span><span>{fmtNum(max, 0)}</span></div>
    </div>
  );
}

function WhatIfBlock({ businessId }: { businessId: number }) {
  const [wf, setWf] = useState<WhatIf | null>(null);
  const dwf = useDebounced(wf, 350);
  const s = useAsync(
    (sig) => biz.sensitivity(businessId, dwf ? { usd: dwf.usd, cny: dwf.cny, key_rate: dwf.key_rate } : undefined, sig),
    [businessId, dwf?.usd, dwf?.cny, dwf?.key_rate],
  );
  const cur = s.data?.current;
  const base = useMemo<WhatIf | null>(
    () => (cur && cur.usd && cur.cny && cur.key_rate ? { usd: cur.usd, cny: cur.cny, key_rate: cur.key_rate } : null),
    [cur],
  );
  useEffect(() => {
    if (wf === null && base) setWf(base);
  }, [wf, base]);

  return (
    <GlassCard as="section">
      <h2 className="mb-1 text-[20px]">Что если: курс и ключевая ставка</h2>
      <p className="mb-5 max-w-3xl text-[14px] text-ink2">
        Подвиньте ползунки – пересчитаем, сколько рублей маржи вы выиграете или потеряете за 3 и 12 месяцев. Расчёт учитывает вашу структуру затрат, валюты закупок и кредит.
      </p>
      {s.error && !s.data ? (
        <ErrorState message={s.error.message} onRetry={s.reload} />
      ) : !s.data ? (
        <Skeleton className="h-48 w-full" />
      ) : s.data.available === false ? (
        <p className="text-ink2">{s.data.reason}</p>
      ) : !base || !wf ? (
        <p className="text-ink2" data-testid="whatif-missing">
          Сценарии курсов и ставки пока недоступны (нет макропрогнозов), поэтому «что если» не посчитать.
        </p>
      ) : (
        <>
          <div className="grid gap-6 md:grid-cols-3">
            <Slider id="slider-usd" label="Курс доллара" unit="₽" value={wf.usd} min={Math.round(base.usd * 0.6)} max={Math.round(base.usd * 1.6)} step={0.5} onChange={(v) => setWf({ ...wf, usd: v })} />
            <Slider id="slider-cny" label="Курс юаня" unit="₽" value={wf.cny} min={Math.round(base.cny * 0.6)} max={Math.round(base.cny * 1.6)} step={0.1} onChange={(v) => setWf({ ...wf, cny: v })} />
            <Slider id="slider-key" label="Ключевая ставка" unit="%" value={wf.key_rate} min={4} max={30} step={0.25} onChange={(v) => setWf({ ...wf, key_rate: v })} />
          </div>
          <div className="mt-3">
            <Button variant="ghost" size="sm" onClick={() => setWf(base)}>Сбросить к текущим значениям</Button>
          </div>
          <EffectTable s={s.data} busy={s.loading} />
        </>
      )}
    </GlassCard>
  );
}

function Money({ v }: { v: number | undefined }) {
  if (v === undefined) return <span>—</span>;
  const cls = v < 0 ? "text-loss" : v > 0 ? "text-gain" : "text-ink2";
  return <span className={`tabular-nums ${cls}`}>{fmtRub(v, true)}</span>;
}

function EffectTable({ s, busy }: { s: Sensitivity; busy: boolean }) {
  const mine = "своё";
  const has = s.scenarios.includes(mine);
  return (
    <div className="mt-6" aria-busy={busy}>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[620px] border-collapse text-left text-[14px]">
          <caption className="sr-only">Влияние факторов на маржу, ₽</caption>
          <thead>
            <tr className="border-b border-line text-ink3">
              <th scope="col" className="py-2 pr-3 font-normal">Фактор</th>
              <th scope="col" className="py-2 pr-3 text-right font-normal">Базовый сценарий, 12 мес.</th>
              <th scope="col" className="py-2 pr-3 text-right font-normal">Ваши значения, 3 мес.</th>
              <th scope="col" className="py-2 text-right font-normal">Ваши значения, 12 мес.</th>
            </tr>
          </thead>
          <tbody>
            {s.factors.filter((x) => x.available).map((x) => (
              <tr key={x.id} className="border-b border-line/60" data-testid={`eff-${x.id}`}>
                <th scope="row" className="py-2.5 pr-3 font-normal">
                  {x.name}
                  <div className="text-[12px] text-ink3">{x.exposure}</div>
                </th>
                <td className="py-2.5 pr-3 text-right"><Money v={x.effects["12"]?.["базовый"]} /></td>
                <td className="py-2.5 pr-3 text-right"><Money v={has ? x.effects["3"]?.[mine] : undefined} /></td>
                <td className="py-2.5 text-right"><Money v={has ? x.effects["12"]?.[mine] : undefined} /></td>
              </tr>
            ))}
            {s.competitive.available && (
              <tr className="border-b border-line/60" data-testid="eff-competitive">
                <th scope="row" className="py-2.5 pr-3 font-normal">
                  {s.competitive.label?.split(":")[0] ?? "Ценовое окно"}
                  <div className="text-[12px] text-ink3">зависит от доли импорта у вас и у конкурентов</div>
                </th>
                <td className="py-2.5 pr-3 text-right"><Money v={s.competitive.effects["12"]?.["базовый"]} /></td>
                <td className="py-2.5 pr-3 text-right"><Money v={has ? s.competitive.effects["3"]?.[mine] : undefined} /></td>
                <td className="py-2.5 text-right"><Money v={has ? s.competitive.effects["12"]?.[mine] : undefined} /></td>
              </tr>
            )}
            <tr className="font-medium">
              <th scope="row" className="py-3 pr-3">Итого на маржу</th>
              <td className="py-3 pr-3 text-right"><Money v={s.net_effect["12"]?.["базовый"]} /></td>
              <td className="py-3 pr-3 text-right"><Money v={has ? s.net_effect["3"]?.[mine] : undefined} /></td>
              <td className="py-3 text-right" data-testid="whatif-total">{has ? <Money v={s.net_effect["12"]?.[mine]} /> : "—"}</td>
            </tr>
          </tbody>
        </table>
      </div>
      {s.competitive.label && <p className="mt-3 text-[14px] text-ink2">{s.competitive.label}.</p>}
      <ul className="mt-3 grid gap-1 text-[13px] leading-relaxed text-ink3">
        <li>
          Формула: эффект = −доля статьи × база затрат ({fmtRub(s.base.cost_base_month)} в месяц) × изменение фактора × коэффициент передачи. {s.base.cost_source}.
        </li>
        {s.notes.map((n, i) => (
          <li key={i}>{n}</li>
        ))}
      </ul>
    </div>
  );
}
