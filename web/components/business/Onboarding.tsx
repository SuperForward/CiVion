"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { biz, type Business, type City } from "@/lib/business";
import { useAsync } from "@/lib/useAsync";
import { useBusiness } from "@/components/app/BusinessProvider";
import { Field, FormError } from "@/components/auth/fields";
import { Button } from "@/components/ui/Button";
import { GlassCard, PageHeader } from "@/components/ui/primitives";
import { UploadZone } from "./DataView";
import { niches, type MatchItem } from "@/lib/niches";

const STEPS = ["О бизнесе", "Город и форма", "Закупки", "Затраты и кредит", "Файлы"];
const TAX = ["ОСНО", "УСН 6%", "УСН 15%", "АУСН", "ПСН", "НПД"];
const CCY = ["RUB", "USD", "CNY", "EUR"];
const COSTS: [string, string][] = [
  ["purchases", "Закупка товара, %"],
  ["logistics", "Логистика, %"],
  ["rent", "Аренда, %"],
  ["payroll", "ФОТ (зарплаты), %"],
  ["energy", "Энергия и коммунальные, %"],
  ["other", "Прочее, %"],
];

type Form = {
  name: string;
  description: string;
  okvedMain: string;
  okvedExtra: string[];
  city: string;
  legal: string;
  tax: string;
  employees: string;
  ccy: Record<string, string>;
  importShare: string;
  compImport: string;
  cost: Record<string, string>;
  creditAmount: string;
  creditRate: string;
  creditFloating: boolean;
  creditTerm: string;
  cash: string;
};

const EMPTY: Form = {
  name: "",
  description: "",
  okvedMain: "",
  okvedExtra: [],
  city: "",
  legal: "",
  tax: "",
  employees: "",
  ccy: { RUB: "", USD: "", CNY: "", EUR: "" },
  importShare: "",
  compImport: "",
  cost: { purchases: "", logistics: "", rent: "", payroll: "", energy: "", other: "" },
  creditAmount: "",
  creditRate: "",
  creditFloating: false,
  creditTerm: "",
  cash: "",
};

const num = (s: string): number | null => {
  const t = s.replace(/\s/g, "").replace(",", ".");
  if (!t) return null;
  const v = Number(t);
  return Number.isFinite(v) ? v : Number.NaN;
};
const pctStr = (v: number | null | undefined) => (v === null || v === undefined ? "" : String(Math.round(v * 10000) / 100));

function fromBusiness(b: Business): Form {
  const p = b.profile;
  return {
    name: b.name,
    description: b.description ?? "",
    okvedMain: b.okved_main ?? "",
    okvedExtra: b.okved_extra ?? [],
    city: b.city_id ?? "",
    legal: b.legal_form ?? "",
    tax: b.tax_regime ?? "",
    employees: b.employees === null ? "" : String(b.employees),
    ccy: Object.fromEntries(CCY.map((c) => [c, pctStr(p.purchase_ccy?.[c])])),
    importShare: pctStr(p.import_share),
    compImport: pctStr(p.competitors_import_share),
    cost: Object.fromEntries(COSTS.map(([k]) => [k, pctStr(p.cost_shares?.[k])])),
    creditAmount: p.credit?.amount ? String(p.credit.amount) : "",
    creditRate: p.credit?.rate ? pctStr(p.credit.rate) : "",
    creditFloating: !!p.credit?.floating,
    creditTerm: p.credit?.term_months ? String(p.credit.term_months) : "",
    cash: p.cash_balance === null ? "" : String(p.cash_balance),
  };
}

function sumOf(rec: Record<string, string>): { sum: number; any: boolean; bad: boolean } {
  let sum = 0;
  let any = false;
  let bad = false;
  for (const v of Object.values(rec)) {
    const n = num(v);
    if (n === null) continue;
    any = true;
    if (Number.isNaN(n)) bad = true;
    else sum += n;
  }
  return { sum, any, bad };
}

function SumLine({ rec, label }: { rec: Record<string, string>; label: string }) {
  const s = sumOf(rec);
  if (!s.any) return <p className="text-[13px] text-ink3">{label}: можно пропустить или заполнить – в сумме должно быть 100%.</p>;
  const ok = !s.bad && Math.abs(s.sum - 100) <= 0.5;
  return (
    <p className={`text-[13px] ${ok ? "text-gain" : "text-warn"}`} data-testid="sum-line">
      Сумма: {Math.round(s.sum * 10) / 10}% {ok ? "– всё сходится" : "(нужно 100%)"}
    </p>
  );
}

export function Onboarding() {
  const router = useRouter();
  const params = useSearchParams();
  const fresh = params.get("new") === "1";
  const { current, loading, refresh, select, upsert, openDemo } = useBusiness();
  const cities = useAsync((s) => biz.cities(s), []);

  const [form, setForm] = useState<Form>(EMPTY);
  const [step, setStep] = useState(1);
  const [skipped, setSkipped] = useState<number[]>([]);
  const [bizId, setBizId] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const initialised = useRef(false);
  const [suggest, setSuggest] = useState<MatchItem[] | null>(null);
  const [suggestBusy, setSuggestBusy] = useState(false);
  const [suggestMode, setSuggestMode] = useState<string>("");

  const findOkved = async () => {
    setError(null);
    if (form.description.trim().length < 3) return setError("Опишите бизнес хотя бы несколькими словами.");
    setSuggestBusy(true);
    try {
      const r = await niches.match(form.description.trim());
      setSuggest(r.items.slice(0, 3));
      setSuggestMode(r.mode);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Не удалось подобрать код. Повторите.");
    } finally {
      setSuggestBusy(false);
    }
  };
  const toggleExtra = (code: string) =>
    setForm((f) => ({ ...f, okvedExtra: f.okvedExtra.includes(code) ? f.okvedExtra.filter((x) => x !== code) : [...f.okvedExtra, code] }));

  // продолжение анкеты: подставляем сохранённое и открываем следующий несохранённый шаг
  useEffect(() => {
    if (initialised.current || loading) return;
    initialised.current = true;
    if (!fresh && current && !current.is_demo) {
      setForm(fromBusiness(current));
      setBizId(current.id);
      setSkipped(current.onboarding.skipped ?? []);
      setStep(current.onboarding.done ? 1 : Math.min(5, Math.max(1, current.onboarding.step)));
    }
  }, [loading, fresh, current]);

  const set = <K extends keyof Form>(k: K, v: Form[K]) => setForm((f) => ({ ...f, [k]: v }));
  const setIn = (k: "ccy" | "cost", key: string, v: string) => setForm((f) => ({ ...f, [k]: { ...f[k], [key]: v } }));

  const validate = (s: number): string | null => {
    if (s === 1 && !form.name.trim()) return "Введите название бизнеса или нажмите «Пропустить».";
    if (s === 2 && form.employees && !(num(form.employees) !== null && Number.isInteger(num(form.employees)) && (num(form.employees) as number) >= 0))
      return "Штат – целое число сотрудников.";
    if (s === 3) {
      const c = sumOf(form.ccy);
      if (c.bad || (c.any && Math.abs(c.sum - 100) > 0.5)) return "Доли валют закупок должны давать в сумме 100%.";
      for (const k of ["importShare", "compImport"] as const) {
        const n = num(form[k]);
        if (n !== null && (Number.isNaN(n) || n < 0 || n > 100)) return "Доля импорта – число от 0 до 100%.";
      }
    }
    if (s === 4) {
      const c = sumOf(form.cost);
      if (c.bad || (c.any && Math.abs(c.sum - 100) > 0.5)) return "Структура затрат должна давать в сумме 100%.";
      const amount = num(form.creditAmount);
      if (amount !== null && (Number.isNaN(amount) || amount < 0)) return "Сумма кредита – неотрицательное число.";
      const rate = num(form.creditRate);
      if (rate !== null && (Number.isNaN(rate) || rate < 0 || rate > 100)) return "Ставка по кредиту – от 0 до 100% годовых.";
      if (form.cash && Number.isNaN(num(form.cash))) return "Остаток денег – число в рублях.";
    }
    return null;
  };

  const saveStep = async (id: number, s: number) => {
    if (s === 1)
      await biz.patch(id, {
        name: form.name.trim() || "Мой бизнес",
        description: form.description,
        okved_main: form.okvedMain || null,
        okved_extra: form.okvedExtra,
      });
    if (s === 2)
      await biz.patch(id, { city_id: form.city || null, legal_form: form.legal || null, tax_regime: form.tax || null, employees: num(form.employees) });
    if (s === 3) {
      const c = sumOf(form.ccy);
      await biz.patchProfile(id, {
        purchase_ccy: c.any ? Object.fromEntries(CCY.map((k) => [k, (num(form.ccy[k]) ?? 0) / 100])) : {},
        import_share: num(form.importShare) === null ? null : (num(form.importShare) as number) / 100,
        competitors_import_share: num(form.compImport) === null ? null : (num(form.compImport) as number) / 100,
      });
    }
    if (s === 4) {
      const c = sumOf(form.cost);
      const amount = num(form.creditAmount) ?? 0;
      await biz.patchProfile(id, {
        cost_shares: c.any ? Object.fromEntries(COSTS.map(([k]) => [k, (num(form.cost[k]) ?? 0) / 100])) : {},
        credit: amount > 0 ? { amount, rate: (num(form.creditRate) ?? 0) / 100, floating: form.creditFloating, term_months: num(form.creditTerm) } : {},
        ...(form.cash ? { cash_balance: num(form.cash) as number } : {}),
      });
    }
  };

  const advance = async (action: "next" | "skip") => {
    setError(null);
    if (action === "next") {
      const v = validate(step);
      if (v) return setError(v);
    }
    setSaving(true);
    try {
      let id = bizId;
      if (id === null) {
        const created = await biz.create({ name: form.name.trim() || "Мой бизнес" });
        id = created.id;
        setBizId(id);
        select(id);
      }
      const nextSkipped = action === "skip" ? [...new Set([...skipped, step])] : skipped.filter((x) => x !== step);
      if (action === "next" && step !== 5) await saveStep(id, step);
      const done = step === 5;
      const saved = await biz.patch(id, { onboarding: { step: done ? 5 : step + 1, skipped: nextSkipped, done } });
      setSkipped(nextSkipped);
      upsert(saved);
      refresh();
      if (done) router.push("/app");
      else setStep(step + 1);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Не удалось сохранить. Повторите.");
    } finally {
      setSaving(false);
    }
  };

  const demo = async () => {
    setError(null);
    setSaving(true);
    try {
      await openDemo();
      router.push("/app");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Не удалось открыть демо.");
      setSaving(false);
    }
  };

  return (
    <>
      <PageHeader
        eyebrow="Анкета бизнеса"
        title="Расскажите о бизнесе"
        lead="Пять коротких шагов. Любой шаг можно пропустить и вернуться позже: ответы сохраняются после каждого шага."
        actions={
          <Button variant="ghost" size="sm" onClick={demo} disabled={saving} data-testid="onboarding-demo">
            Посмотреть демо
          </Button>
        }
      />
      <GlassCard as="section" className="max-w-3xl">
        <div className="mb-6">
          <div className="mb-2 flex items-center justify-between text-[14px] text-ink2">
            <span data-testid="onboarding-step">
              Шаг {step} из 5: {STEPS[step - 1]}
            </span>
            <span>{Math.round((step / 5) * 100)}%</span>
          </div>
          <div className="h-1.5 overflow-hidden rounded-full bg-glass3" role="progressbar" aria-valuemin={0} aria-valuemax={5} aria-valuenow={step} aria-label="Прогресс анкеты">
            <div className="h-full rounded-full bg-cyan transition-[width]" style={{ width: `${(step / 5) * 100}%` }} />
          </div>
          <ol className="mt-3 flex flex-wrap gap-1.5 text-[12px]">
            {STEPS.map((t, i) => (
              <li key={t}>
                <button
                  type="button"
                  disabled={i + 1 > step && bizId === null}
                  onClick={() => setStep(i + 1)}
                  aria-current={i + 1 === step ? "step" : undefined}
                  className={`rounded-full px-3 py-1 ${i + 1 === step ? "bg-ink text-bg" : skipped.includes(i + 1) ? "bg-glass3 text-ink3 line-through" : "bg-glass3 text-ink2"} disabled:opacity-50`}
                >
                  {i + 1}. {t}
                </button>
              </li>
            ))}
          </ol>
        </div>

        <div className="grid gap-5">
          {step === 1 && (
            <>
              <Field label="Название бизнеса" value={form.name} onChange={(e) => set("name", e.target.value)} maxLength={255} placeholder="Например, Цветочный магазин «Ромашка»" />
              <div className="grid gap-1.5">
                <label htmlFor="ob-desc" className="text-[14px] text-ink2">Чем вы занимаетесь – своими словами</label>
                <textarea
                  id="ob-desc"
                  value={form.description}
                  onChange={(e) => set("description", e.target.value)}
                  rows={5}
                  maxLength={5000}
                  placeholder="Например: продаю цветы и подарки в Казани, закупаю в Голландии и в Китае, есть небольшой интернет-магазин."
                  className="rounded-lg border border-line bg-glass px-3.5 py-3 text-[16px] text-ink outline-none placeholder:text-ink3 focus:border-cyan"
                />
                <p className="text-[13px] text-ink3">По описанию подберём код ОКВЭД: от него зависят сезонность, смежные ниши и индексы ниши.</p>
                <div className="flex flex-wrap items-center gap-3">
                  <Button variant="ghost" size="sm" onClick={findOkved} disabled={suggestBusy} data-testid="okved-suggest-btn">
                    {suggestBusy ? "Подбираем…" : "Подобрать вид деятельности"}
                  </Button>
                  {form.okvedMain && !suggest && (
                    <span className="text-[14px] text-ink2" data-testid="okved-current">Сохранён код: {form.okvedMain}</span>
                  )}
                </div>
              </div>
              {suggest && (
                <fieldset className="grid gap-2 rounded-lg border border-line bg-glass2 p-4" data-testid="okved-suggestions">
                  <legend className="px-1 text-[14px] text-ink2">
                    Похоже на это. Выберите основной вид деятельности{suggestMode === "lexical" ? " (подбор по словам, без модели смысла)" : ""}
                  </legend>
                  {suggest.length === 0 && <p className="text-ink2">Ничего не нашлось – попробуйте описать подробнее.</p>}
                  {suggest.map((m, i) => (
                    <div key={m.okved} className="grid gap-1 rounded-lg border border-line/60 px-3 py-2">
                      <label className="flex items-start gap-2 text-[15px]">
                        <input
                          type="radio"
                          name="okved-main"
                          checked={form.okvedMain === m.okved}
                          onChange={() => setForm((f) => ({ ...f, okvedMain: m.okved, okvedExtra: f.okvedExtra.filter((x) => x !== m.okved) }))}
                          data-testid={`okved-option-${m.okved}`}
                          className="mt-1 h-4 w-4 accent-[var(--cyan)]"
                        />
                        <span>
                          <b className="font-medium">{m.okved}</b> {m.label}
                          <span className="block text-[13px] text-ink3">{m.name}</span>
                        </span>
                      </label>
                      {i > 0 && form.okvedMain !== m.okved && (
                        <label className="ml-6 flex items-center gap-2 text-[13px] text-ink2">
                          <input type="checkbox" checked={form.okvedExtra.includes(m.okved)} onChange={() => toggleExtra(m.okved)} className="h-4 w-4 accent-[var(--cyan)]" data-testid={`okved-extra-${m.okved}`} />
                          также занимаюсь этим (дополнительный вид)
                        </label>
                      )}
                    </div>
                  ))}
                  {form.okvedMain && (
                    <p className="text-[13px] text-gain" data-testid="okved-confirmed">
                      Основной вид: {form.okvedMain}{form.okvedExtra.length ? `; дополнительные: ${form.okvedExtra.join(", ")}` : ""}. Сохранится при переходе к следующему шагу.
                    </p>
                  )}
                </fieldset>
              )}
            </>
          )}

          {step === 2 && (
            <>
              <div className="grid gap-1.5">
                <label htmlFor="ob-city" className="text-[14px] text-ink2">Город</label>
                <select id="ob-city" value={form.city} onChange={(e) => set("city", e.target.value)} className="h-12 rounded-lg border border-line bg-surface px-3 text-[16px] text-ink outline-none focus:border-cyan">
                  <option value="">Не выбран</option>
                  {(cities.data?.items ?? []).map((c: City) => (
                    <option key={c.code} value={c.code}>{c.name}</option>
                  ))}
                </select>
              </div>
              <fieldset className="grid gap-1.5">
                <legend className="mb-1.5 text-[14px] text-ink2">Форма</legend>
                <div className="flex gap-4">
                  {["ИП", "ООО"].map((x) => (
                    <label key={x} className="flex items-center gap-2 text-[16px]">
                      <input type="radio" name="legal" value={x} checked={form.legal === x} onChange={() => set("legal", x)} className="h-4 w-4 accent-[var(--cyan)]" />
                      {x}
                    </label>
                  ))}
                </div>
              </fieldset>
              <div className="grid gap-1.5">
                <label htmlFor="ob-tax" className="text-[14px] text-ink2">Налоговый режим</label>
                <select id="ob-tax" value={form.tax} onChange={(e) => set("tax", e.target.value)} className="h-12 rounded-lg border border-line bg-surface px-3 text-[16px] text-ink outline-none focus:border-cyan">
                  <option value="">Не выбран</option>
                  {TAX.map((t) => (
                    <option key={t} value={t}>{t}</option>
                  ))}
                </select>
              </div>
              <Field label="Штат, человек" type="number" min={0} inputMode="numeric" value={form.employees} onChange={(e) => set("employees", e.target.value)} />
            </>
          )}

          {step === 3 && (
            <>
              <fieldset className="grid gap-3">
                <legend className="mb-1 text-[14px] text-ink2">В какой валюте вы платите поставщикам, % от закупок</legend>
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                  {CCY.map((c) => (
                    <Field key={c} label={`${c}, %`} type="number" min={0} max={100} step="any" value={form.ccy[c]} onChange={(e) => setIn("ccy", c, e.target.value)} />
                  ))}
                </div>
                <SumLine rec={form.ccy} label="Валюты" />
              </fieldset>
              <div className="grid gap-3 sm:grid-cols-2">
                <Field label="Доля импорта в ваших закупках, %" type="number" min={0} max={100} step="any" value={form.importShare} onChange={(e) => set("importShare", e.target.value)} />
                <Field
                  label="Доля импорта у конкурентов, %"
                  type="number"
                  min={0}
                  max={100}
                  step="any"
                  value={form.compImport}
                  onChange={(e) => set("compImport", e.target.value)}
                  hint="Откуда закупаются конкуренты. Если они импортируют больше вас, рост курса даёт вам окно для повышения цены."
                />
              </div>
            </>
          )}

          {step === 4 && (
            <>
              <fieldset className="grid gap-3">
                <legend className="mb-1 text-[14px] text-ink2">Из чего состоят затраты, % от всех затрат</legend>
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                  {COSTS.map(([k, label]) => (
                    <Field key={k} label={label} type="number" min={0} max={100} step="any" value={form.cost[k]} onChange={(e) => setIn("cost", k, e.target.value)} />
                  ))}
                </div>
                <SumLine rec={form.cost} label="Затраты" />
              </fieldset>
              <fieldset className="grid gap-3">
                <legend className="mb-1 text-[14px] text-ink2">Кредит (если есть)</legend>
                <div className="grid gap-3 sm:grid-cols-3">
                  <Field label="Сумма кредита, ₽" type="number" min={0} step="any" value={form.creditAmount} onChange={(e) => set("creditAmount", e.target.value)} />
                  <Field label="Ставка, % годовых" type="number" min={0} max={100} step="any" value={form.creditRate} onChange={(e) => set("creditRate", e.target.value)} />
                  <Field label="Срок, мес. (необязательно)" type="number" min={1} value={form.creditTerm} onChange={(e) => set("creditTerm", e.target.value)} />
                </div>
                <label className="flex items-center gap-2 text-[16px]">
                  <input type="checkbox" checked={form.creditFloating} onChange={(e) => set("creditFloating", e.target.checked)} className="h-4 w-4 accent-[var(--cyan)]" />
                  Ставка плавающая (зависит от ключевой ставки)
                </label>
              </fieldset>
              <Field label="Остаток денег на счёте, ₽" type="number" step="any" value={form.cash} onChange={(e) => set("cash", e.target.value)} hint="Нужен для прогноза денежного потока. Выписка из банка обновит его сама." />
            </>
          )}

          {step === 5 && bizId !== null && (
            <div className="grid gap-4">
              <p className="text-[15px] text-ink2">
                Загрузите продажи, закупки, расходы по шаблонам, выписку 1С или чеки ОФД – тогда появятся прогноз выручки и денежный поток. Шаблоны можно скачать в разделе «Мои данные».
              </p>
              <UploadZone businessId={bizId} onUploaded={refresh} compact />
            </div>
          )}

          <FormError message={error} />

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line pt-5">
            <Button variant="ghost" size="sm" onClick={() => setStep((s) => Math.max(1, s - 1))} disabled={step === 1 || saving}>
              Назад
            </Button>
            <div className="flex flex-wrap gap-2">
              <Button variant="ghost" size="sm" onClick={() => advance("skip")} disabled={saving} data-testid="onboarding-skip">
                {step === 5 ? "Сделаю позже" : "Пропустить"}
              </Button>
              <Button variant="solid" size="sm" onClick={() => advance("next")} disabled={saving} data-testid="onboarding-next">
                {saving ? "Сохраняем…" : step === 5 ? "Готово" : "Далее"}
              </Button>
            </div>
          </div>
        </div>
      </GlassCard>
    </>
  );
}
