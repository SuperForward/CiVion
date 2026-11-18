"use client";

import { useMemo, useState } from "react";
import { fmtRub } from "@/lib/business";
import { fmtDate } from "@/lib/format";
import { taxes, type BusinessTaxes, type RuleParam, type TaxRow, type TaxThreshold } from "@/lib/taxes";
import { useAsync } from "@/lib/useAsync";
import { useBusiness } from "@/components/app/BusinessProvider";
import { Button } from "@/components/ui/Button";
import { Chip, EmptyState, ErrorState, GlassCard, PageHeader, Skeleton, StatTile } from "@/components/ui/primitives";
import { ReadOnlyNote } from "./DataView";

const YEARS = [2025, 2026, 2027] as const;
const REGIMES = ["НПД", "УСН 6%", "УСН 15%", "АУСН", "ПСН", "ОСНО"] as const;
const FORMS = ["ИП", "ООО"] as const;
const COMPONENT_NAMES: Record<string, string> = {
  tax: "Налог режима",
  vat: "НДС",
  owner_contrib: "Взносы ИП за себя",
  payroll_contrib: "Взносы с зарплаты",
};
const MONTHS = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"];

function Warn({ title }: { title: string }) {
  return (
    <span role="img" aria-label="не проверено" title={title} className="cursor-help text-warn" data-testid="unverified-icon">
      ⚠
    </span>
  );
}

function monthName(iso: string): string {
  const d = new Date(iso);
  return `${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}`;
}

export function TaxesPage() {
  const { current, loading } = useBusiness();
  const id = current?.id;
  const [year, setYear] = useState<number | undefined>(undefined);
  const [patent, setPatent] = useState("");
  const [patentApplied, setPatentApplied] = useState<number | undefined>(undefined);
  const [sel, setSel] = useState<{ form: string; regime: string } | null>(null);
  const extra = useMemo(() => (patentApplied !== undefined ? { patent_cost: patentApplied } : undefined), [patentApplied]);
  const t = useAsync(
    (s) => (id ? taxes.business(id, year, extra, s) : Promise.resolve(null)),
    [id, year, patentApplied],
  );
  const ry = t.data?.year ?? year ?? 2026;
  const rules = useAsync((s) => taxes.rules(ry, s), [ry]);
  const ruleMap = useMemo(() => {
    const m: Record<string, RuleParam> = {};
    for (const p of rules.data?.items ?? []) m[p.id] = p;
    return m;
  }, [rules.data]);

  if (loading) return <Skeleton className="h-64 w-full" />;
  if (!current)
    return (
      <>
        <PageHeader eyebrow="Мой бизнес" title="Налоги" lead="Сравнение режимов, пороги и календарь платежей." />
        <EmptyState title="Сначала создайте бизнес" action={<Button href="/app/onboarding" variant="solid" size="sm">Заполнить анкету</Button>}>
          Укажите форму, режим и загрузите продажи – посчитаем налоговую нагрузку по всем режимам.
        </EmptyState>
      </>
    );
  const d = t.data;
  return (
    <>
      <PageHeader
        eyebrow={current.name}
        title="Налоги"
        lead="Налоговая нагрузка за год по всем режимам и обеим формам, пороги по прогнозу выручки и платежи ближайших месяцев."
      />
      {current.read_only && <ReadOnlyNote />}
      <Disclaimer text={d?.disclaimer} />
      {t.loading && !d ? (
        <Skeleton className="h-96 w-full" />
      ) : t.error || !d ? (
        <ErrorState message={t.error?.message} onRetry={t.reload} />
      ) : !d.available ? (
        <EmptyState title="Налоги пока не посчитаны" action={<Button href="/app/data" variant="solid" size="sm">Загрузить продажи</Button>}>
          {d.reason}
        </EmptyState>
      ) : (
        <div className="grid gap-6">
          <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Год правил">
            <span className="text-[13px] text-ink3">Год расчёта:</span>
            {YEARS.map((y) => (
              <Chip key={y} active={d.year === y} onClick={() => setYear(y)}>
                {y}
              </Chip>
            ))}
            {d.meta && <span className="text-[13px] text-ink3">выручка в расчёте: {fmtRub(d.meta.annual_revenue)} ({d.meta.revenue_source})</span>}
          </div>
          <Recommendation d={d} />
          <ComparisonTable d={d} sel={sel} onSel={setSel} ruleMap={ruleMap} />
          <PatentInput value={patent} onChange={setPatent} applied={patentApplied} onApply={(v) => setPatentApplied(v)} />
          {sel && <Details row={d.comparison?.find((r) => r.legal_form === sel.form && r.regime === sel.regime)} ruleMap={ruleMap} onClose={() => setSel(null)} />}
          <Thresholds items={d.thresholds ?? []} regime={d.current.regime} />
          <Calendar d={d} />
          <Assumptions d={d} ruleMap={ruleMap} />
        </div>
      )}
    </>
  );
}

function Disclaimer({ text }: { text?: string }) {
  return (
    <div role="note" className="mb-6 rounded-card border border-line bg-glass2 px-4 py-3 text-[14px] text-ink2" data-testid="tax-disclaimer">
      <b className="font-medium text-ink">Проверьте с бухгалтером.</b> {text ?? "Ориентир, а не налоговая консультация."} Расчёт опирается на правила
      года из справочника с нормами НК РФ; параметры без подтверждения помечены значком ⚠.
    </div>
  );
}

function Recommendation({ d }: { d: BusinessTaxes }) {
  const rec = d.recommendation;
  const dec = d.decision;
  if (!rec) {
    return (
      <GlassCard>
        <p className="text-ink2">Ни один режим не подходит под ваши цифры. Проверьте лимиты в таблице ниже.</p>
      </GlassCard>
    );
  }
  const saving = rec.saving_vs_current ?? 0;
  const label = rec.id.replace("|", " · ");
  return (
    <GlassCard className="grid gap-5 border-cyan/40" as="section">
      <div className="grid gap-4 md:grid-cols-3">
        <StatTile label="Выгоднее всего (по цифрам года)" value={label} hint={rec.variant ?? undefined} />
        <StatTile label="Нагрузка в год" value={fmtRub(rec.total)} hint={rec.current_total !== null ? `сейчас ${rec.current_id?.replace("|", " · ")}: ${fmtRub(rec.current_total)}` : "текущий режим не рассчитан"} />
        <StatTile
          label="Экономия против текущего"
          value={saving > 0 ? fmtRub(saving) : "—"}
          tone={saving > 0 ? "gain" : "neutral"}
          hint={saving > 0 ? "налоги, НДС и взносы за год" : "ваш режим уже самый выгодный"}
        />
      </div>
      <div data-testid="recommendation">
        {dec?.signal && dec.alternative && dec.plan ? (
          <div className="grid gap-2 text-[15px] leading-relaxed text-ink2">
            <p>
              <b className="font-medium text-ink">Переплата.</b> По правилам {dec.year} года {dec.alternative.id.replace("|", " · ")} дешевле текущего на{" "}
              <b className="text-gain">{fmtRub(dec.saving)}</b> в год ({Math.round((dec.saving_share ?? 0) * 100)}%).
            </p>
            <ul className="list-disc pl-5">
              {dec.plan.steps.map((s) => (
                <li key={s}>{s}</li>
              ))}
            </ul>
            {dec.plan.deadline && (
              <p>
                Срок: <b className="font-medium text-ink">до {fmtDate(dec.plan.deadline)}</b>{" "}
                <a className="underline underline-offset-2" href={dec.plan.source_url} target="_blank" rel="noreferrer">
                  {dec.plan.norm}
                </a>
              </p>
            )}
          </div>
        ) : (
          <p className="text-[15px] text-ink2">
            Смена режима сейчас не даёт заметной выгоды: порог сигнала – экономия от 30 000 ₽ в год и от 5% текущей нагрузки.
          </p>
        )}
      </div>
    </GlassCard>
  );
}

function cellText(r: TaxRow) {
  if (r.needs_input) return "нужны данные";
  if (!r.eligible) return "недоступно";
  return fmtRub(r.total);
}

function ComparisonTable({ d, sel, onSel, ruleMap }: { d: BusinessTaxes; sel: { form: string; regime: string } | null; onSel: (s: { form: string; regime: string }) => void; ruleMap: Record<string, RuleParam> }) {
  const rows = d.comparison ?? [];
  const get = (form: string, regime: string) => rows.find((r) => r.legal_form === form && r.regime === regime);
  const bestId = d.recommendation?.id;
  return (
    <GlassCard as="section">
      <h2 className="mb-1 text-[20px] tracking-[-0.02em]">Сравнение режимов за {d.year} год</h2>
      <p className="mb-4 text-[14px] text-ink2">
        Полная нагрузка: налог + НДС + взносы владельца + взносы с зарплаты. Нажмите на сумму, чтобы увидеть состав и нормы.
      </p>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[520px] border-collapse text-[15px]" data-testid="tax-table">
          <caption className="sr-only">Годовая налоговая нагрузка по режимам и формам</caption>
          <thead>
            <tr className="border-b border-line text-left text-[13px] text-ink3">
              <th scope="col" className="py-2 pr-3 font-normal">Режим</th>
              {FORMS.map((f) => (
                <th key={f} scope="col" className="px-3 py-2 text-right font-normal">
                  {f}
                  {d.current.legal_form === f && <span className="ml-1.5 text-ink2">(сейчас)</span>}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {REGIMES.map((reg) => (
              <tr key={reg} className="border-b border-line/60">
                <th scope="row" className="py-2.5 pr-3 text-left font-medium">
                  {reg}
                  {d.current.regime === reg && <span className="ml-1.5 text-[12px] font-normal text-ink3">текущий</span>}
                </th>
                {FORMS.map((form) => {
                  const r = get(form, reg);
                  if (!r) return <td key={form} />;
                  const isBest = r.id === bestId;
                  const isCur = d.current.legal_form === form && d.current.regime === reg;
                  const active = sel?.form === form && sel?.regime === reg;
                  const warnTitle = r.unverified.length
                    ? "Есть непроверенные параметры: " + r.unverified.map((u) => ruleMap[u]?.norm ?? u).slice(0, 4).join("; ")
                    : "";
                  return (
                    <td key={form} className="px-3 py-1.5 text-right">
                      <button
                        type="button"
                        onClick={() => onSel({ form, regime: reg })}
                        aria-pressed={active}
                        data-testid={`cell-${form}-${reg}`}
                        className={`rounded-lg px-3 py-1.5 tabular-nums transition-colors hover:bg-glass3 ${active ? "bg-glass3" : ""} ${
                          !r.eligible ? "text-ink3" : isBest ? "font-medium text-gain ring-1 ring-gain/50" : ""
                        } ${isCur ? "underline decoration-dotted underline-offset-4" : ""}`}
                      >
                        {cellText(r)}
                        {isBest && <span className="ml-1.5 text-[12px] font-normal">выгоднее всего</span>}
                        {r.unverified.length > 0 && r.eligible && <span className="ml-1.5"><Warn title={warnTitle} /></span>}
                      </button>
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </GlassCard>
  );
}

function PatentInput({ value, onChange, applied, onApply }: { value: string; onChange: (v: string) => void; applied: number | undefined; onApply: (v: number | undefined) => void }) {
  return (
    <GlassCard as="section" className="grid gap-3">
      <h2 className="text-[18px] tracking-[-0.02em]">Стоимость патента (ПСН)</h2>
      <p className="text-[14px] text-ink2">
        Потенциальный доход для патента устанавливает закон региона; в справочнике он не заполнен, потому что значения не сверены с официальными
        источниками. Посчитайте стоимость в{" "}
        <a className="underline underline-offset-2" href="https://www.nalog.gov.ru/rn77/service/patent/" target="_blank" rel="noreferrer">
          калькуляторе ФНС
        </a>{" "}
        и введите за год.
      </p>
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          const n = Number(value.replace(/\s/g, "").replace(",", "."));
          onApply(Number.isFinite(n) && n > 0 ? n : undefined);
        }}
      >
        <label className="grid gap-1 text-[13px] text-ink3">
          Стоимость патента за год, ₽
          <input
            inputMode="decimal"
            value={value}
            onChange={(e) => onChange(e.target.value)}
            placeholder="например 120000"
            className="w-48 rounded-lg border border-line bg-surface2 px-3 py-2 text-[15px] text-ink"
            data-testid="patent-input"
          />
        </label>
        <Button variant="solid" size="sm" type="submit">Пересчитать ПСН</Button>
        {applied !== undefined && (
          <Button variant="ghost" size="sm" type="button" onClick={() => { onApply(undefined); onChange(""); }}>
            Сбросить
          </Button>
        )}
      </form>
    </GlassCard>
  );
}

function Details({ row, ruleMap, onClose }: { row: TaxRow | undefined; ruleMap: Record<string, RuleParam>; onClose: () => void }) {
  if (!row) return null;
  const used = row.params_used.map((u) => ruleMap[u]).filter(Boolean);
  return (
    <GlassCard as="section" className="grid gap-4" >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-[20px] tracking-[-0.02em]" data-testid="tax-details-title">
          {row.legal_form} · {row.regime}
          {row.variant && <span className="ml-2 text-[14px] font-normal text-ink2">{row.variant}</span>}
        </h2>
        <Button variant="ghost" size="sm" type="button" onClick={onClose}>Свернуть</Button>
      </div>
      {!row.eligible || row.needs_input ? (
        <ul className="list-disc pl-5 text-[15px] text-ink2">
          {row.reasons.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
      ) : (
        <>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {(["tax", "vat", "owner_contrib", "payroll_contrib"] as const).map((k) => (
              <StatTile key={k} label={COMPONENT_NAMES[k]} value={fmtRub(row.components[k] ?? 0)} />
            ))}
          </div>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[480px] border-collapse text-[14px]">
              <caption className="sr-only">Состав нагрузки</caption>
              <tbody>
                {row.lines.map((l) => (
                  <tr key={l.id + l.label} className="border-b border-line/60 align-top">
                    <th scope="row" className="py-2 pr-3 text-left font-normal">
                      {l.label}
                      {l.note && <div className="text-[12px] text-ink3">{l.note}</div>}
                    </th>
                    <td className="px-3 py-2 text-right tabular-nums">{fmtRub(l.amount)}</td>
                    <td className="py-2 pl-3 text-[12px] text-ink3">{l.norm}</td>
                  </tr>
                ))}
                <tr>
                  <th scope="row" className="py-2 pr-3 text-left font-medium">Итого за год</th>
                  <td className="px-3 py-2 text-right font-medium tabular-nums">{fmtRub(row.total)}</td>
                  <td />
                </tr>
              </tbody>
            </table>
          </div>
          {row.notes.length > 0 && (
            <ul className="list-disc pl-5 text-[13px] text-ink2">
              {row.notes.map((n) => (
                <li key={n}>{n}</li>
              ))}
            </ul>
          )}
        </>
      )}
      {used.length > 0 && (
        <details className="text-[13px] text-ink2">
          <summary className="cursor-pointer">Нормы и источники ({used.length})</summary>
          <ul className="mt-2 grid gap-1.5">
            {used.map((p) => (
              <li key={p.id}>
                {!p.verified && <Warn title={p.note ?? "Значение не подтверждено"} />}{" "}
                <a className="underline underline-offset-2" href={p.source_url} target="_blank" rel="noreferrer">
                  {p.norm}
                </a>
                : <span className="tabular-nums">{typeof p.value === "object" ? JSON.stringify(p.value) : String(p.value)}</span> {p.unit}
                {!p.verified && p.note && <span className="text-warn"> – {p.note}</span>}
              </li>
            ))}
          </ul>
        </details>
      )}
    </GlassCard>
  );
}

function Thresholds({ items, regime }: { items: TaxThreshold[]; regime: string | null }) {
  return (
    <GlassCard as="section" className="grid gap-4">
      <div>
        <h2 className="text-[20px] tracking-[-0.02em]">Пороги по прогнозу выручки</h2>
        <p className="mt-1 text-[14px] text-ink2">Когда накопленная с января выручка (факт и прогноз P50, дальше повтор сезона) дойдёт до порога.</p>
      </div>
      {items.length === 0 ? (
        <p className="text-ink2">Для режима «{regime ?? "не указан"}» пороги по выручке не отслеживаются.</p>
      ) : (
        <ul className="grid gap-3" data-testid="thresholds">
          {items.map((t) => {
            const soon = t.crossing_month !== null && !t.already && (t.months_from_now ?? 99) <= 12;
            return (
              <li key={t.id} className="grid gap-1.5 rounded-[10px] border border-line bg-surface2 p-4">
                <div className="flex flex-wrap items-center gap-2">
                  <b className="font-medium">{t.title}</b>
                  <span className="tabular-nums text-ink2">{fmtRub(t.threshold)}</span>
                  {!t.verified && <Warn title="Значение порога не подтверждено" />}
                  {t.crossing_month ? (
                    <Chip tone={t.already ? "loss" : soon ? "warn" : "neutral"}>
                      {t.already ? "уже превышен: " : `через ${t.months_from_now} мес.: `}
                      {monthName(t.crossing_month)}
                    </Chip>
                  ) : (
                    <Chip tone="gain">в прогнозе не превышается</Chip>
                  )}
                </div>
                {t.consequence && <p className="text-[14px] leading-relaxed text-ink2">{t.consequence}</p>}
                {t.impact_note && <p className="text-[14px] text-ink2">{t.impact_note}</p>}
                {t.note && <p className="text-[13px] text-ink3">{t.note}</p>}
                <a className="text-[12px] text-ink3 underline underline-offset-2" href={t.source_url} target="_blank" rel="noreferrer">
                  {t.norm}
                </a>
              </li>
            );
          })}
        </ul>
      )}
    </GlassCard>
  );
}

function Calendar({ d }: { d: BusinessTaxes }) {
  return (
    <GlassCard as="section" className="grid gap-3">
      <h2 className="text-[20px] tracking-[-0.02em]">Платежи и отчётность на 3 месяца</h2>
      {d.calendar.length === 0 ? (
        <p className="text-ink2">В ближайшие 3 месяца обязательных сроков по вашему режиму нет.</p>
      ) : (
        <ul className="grid gap-1.5" data-testid="tax-calendar">
          {d.calendar.map((e) => (
            <li key={e.date + e.title} className="grid grid-cols-[6.5rem_1fr] gap-3 border-b border-line/60 py-2 text-[15px]">
              <span className="tabular-nums text-ink2">
                {fmtDate(e.date)}
                {e.moved && (
                  <span className="block text-[11px] text-ink3" title={`Срок по НК: ${fmtDate(e.nominal)} (выходной) – перенос на понедельник`}>
                    перенос с {fmtDate(e.nominal)}
                  </span>
                )}
              </span>
              <span>
                {e.title}{" "}
                <a className="text-[12px] text-ink3 underline underline-offset-2" href={e.source_url} target="_blank" rel="noreferrer">
                  {e.norm}
                </a>
                {!e.verified && <>{" "}<Warn title="Срок не сверён с текстом нормы" /></>}
              </span>
            </li>
          ))}
        </ul>
      )}
      <p className="text-[12px] text-ink3">Праздничные дни не учтены: сверяйтесь с производственным календарём. Суммы платежей – в сравнении выше.</p>
    </GlassCard>
  );
}

function Assumptions({ d, ruleMap }: { d: BusinessTaxes; ruleMap: Record<string, RuleParam> }) {
  const unv = (d.unverified_used ?? []).map((u) => ruleMap[u]).filter(Boolean);
  return (
    <GlassCard as="section" className="grid gap-3">
      <h2 className="text-[18px] tracking-[-0.02em]">Допущения и непроверенные параметры</h2>
      <ul className="list-disc pl-5 text-[14px] text-ink2">
        {(d.meta?.assumptions ?? []).map((a) => (
          <li key={a}>{a}</li>
        ))}
        {(d.notes ?? []).map((a) => (
          <li key={a}>{a}</li>
        ))}
      </ul>
      {unv.length > 0 && (
        <div data-testid="unverified-list">
          <p className="mb-1 text-[14px] text-ink2">
            <Warn title="не проверено" /> Эти параметры использованы в расчёте, но не подтверждены текстом нормы или официальной публикацией:
          </p>
          <ul className="grid gap-1 text-[13px] text-ink2">
            {unv.map((p) => (
              <li key={p.id}>
                <a className="underline underline-offset-2" href={p.source_url} target="_blank" rel="noreferrer">
                  {p.norm}
                </a>{" "}
                – {p.note}
              </li>
            ))}
          </ul>
        </div>
      )}
    </GlassCard>
  );
}
