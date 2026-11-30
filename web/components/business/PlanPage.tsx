"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { advice, addDays, effectLabel, rubLabel, URGENCY_ORDER, type Explain, type PlanAction, type PricingArgs } from "@/lib/advice";
import { fmtDate } from "@/lib/format";
import { useAsync } from "@/lib/useAsync";
import { useBusiness } from "@/components/app/BusinessProvider";
import { Button } from "@/components/ui/Button";
import { Chip, EmptyState, ErrorState, GlassCard, PageHeader, Skeleton } from "@/components/ui/primitives";
import { ReadOnlyNote } from "./DataView";

const URGENCY_TITLE: Record<string, string> = { "сейчас": "Сейчас", "в этом месяце": "В этом месяце", "в квартале": "В квартале" };
const URGENCY_HINT: Record<string, string> = {
  "сейчас": "Срок – ближайшие дни",
  "в этом месяце": "Срок – около месяца",
  "в квартале": "Срок – до трёх месяцев",
};
const SNOOZE: { label: string; days: number }[] = [
  { label: "На неделю", days: 7 },
  { label: "На 2 недели", days: 14 },
  { label: "На месяц", days: 30 },
  { label: "На 3 месяца", days: 90 },
];
const isPriceRule = (id: string) => id.startsWith("price_");

/** Копирование в буфер обмена с запасным путём для браузеров без Clipboard API. */
async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      ta.remove();
      return ok;
    } catch {
      return false;
    }
  }
}

function Why({ id }: { id: number }) {
  const ex = useAsync<Explain>((s) => advice.explain(id, s), [id]);
  if (ex.loading) return <Skeleton className="h-24 w-full" />;
  if (ex.error || !ex.data) return <ErrorState message={ex.error?.message} onRetry={ex.reload} />;
  const d = ex.data;
  return (
    <div className="grid gap-3 rounded-[10px] border border-line bg-surface2 p-4" data-testid="why">
      <ul className="grid gap-2 text-[14px]">
        {d.facts.map((f) => (
          <li key={f.key} className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-0.5">
            <span className="text-ink2">{f.label}</span>
            <span className="text-right">
              <b className="font-medium tabular-nums">{f.display}</b> <span className="text-ink3">· {f.source}</span>
            </span>
          </li>
        ))}
      </ul>
      {d.confidence && (
        <p className="text-[13px] text-ink3">
          Доверие {Math.round(d.confidence.total * 100)}%: правило {Math.round(d.confidence.rule * 100)}% × данные {Math.round(d.confidence.data * 100)}% ({d.confidence.data_note}).{" "}
          {d.how}
        </p>
      )}
      {d.effect_note && <p className="text-[13px] text-ink3">{d.effect_note}</p>}
    </div>
  );
}

function ActionCard({
  a,
  readOnly,
  onChanged,
  onPricing,
  nested = false,
}: {
  a: PlanAction;
  readOnly: boolean;
  onChanged: () => void;
  onPricing: () => void;
  nested?: boolean;
}) {
  const [why, setWhy] = useState(false);
  const [mode, setMode] = useState<"" | "snooze" | "dismiss">("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const run = async (body: Parameters<typeof advice.patch>[1]) => {
    setBusy(true);
    setErr(null);
    try {
      await advice.patch(a.id, body);
      onChanged();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Не удалось сохранить");
    } finally {
      setBusy(false);
    }
  };

  return (
    <article className={`grid gap-3 rounded-card border border-line p-5 ${nested ? "bg-surface2" : "bg-glass"}`} data-testid={nested ? "alt-card" : "action-card"} data-rule={a.rule_id} aria-label={a.title}>
      <div className="flex flex-wrap items-center gap-2">
        <Chip>{a.category}</Chip>
        {a.status === "snoozed" && <Chip tone="warn">отложено до {fmtDate(a.snoozed_until)}</Chip>}
        <span className="ml-auto text-[13px] text-ink3">{a.due ? `Срок: ${fmtDate(a.due)}` : ""}</span>
      </div>
      <h3 className="text-[18px] font-normal leading-snug tracking-[-0.01em]">{a.title}</h3>
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <span className="text-[20px] tracking-[-0.01em] tabular-nums" data-testid="action-effect">{effectLabel(a)}</span>
        {a.effect_note && <span className="text-[13px] text-ink3">оценка, не гарантия</span>}
      </div>
      {a.text && (
        <div className="grid max-w-3xl gap-1.5 text-[15px] leading-relaxed text-ink2" data-testid="action-text">
          {a.text.split(/ (?=(?:Конкурентная среда|Оценка|Варианты для рассмотрения|Как устранить|Сколько|Что сделать):)/).map((part, i) => {
            const m = part.match(/^(Ситуация|Конкурентная среда|Оценка|Варианты для рассмотрения|Как устранить|Что случится|Сколько|Что сделать):\s*(.*)$/s);
            return (
              <p key={i}>
                {m ? <><b className="font-medium text-ink">{m[1]}:</b> {m[2]}</> : part}
              </p>
            );
          })}
        </div>
      )}

      {mode === "snooze" && (
        <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Отложить на">
          {SNOOZE.map((s) => (
            <Button key={s.days} variant="ghost" size="sm" disabled={busy} onClick={() => run({ status: "snoozed", until: addDays(s.days) })}>
              {s.label}
            </Button>
          ))}
          <Button variant="ghost" size="sm" onClick={() => setMode("")}>Отмена</Button>
        </div>
      )}
      {mode === "dismiss" && (
        <div className="grid gap-2">
          <label htmlFor={`why-${a.id}`} className="text-[13px] text-ink3">Почему не актуально? Это помогает точнее подбирать варианты.</label>
          <input
            id={`why-${a.id}`}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            maxLength={200}
            placeholder="Например: уже сделали, не наш случай"
            className="h-10 rounded-[10px] border border-line bg-surface2 px-3 text-[15px] text-ink placeholder:text-ink3 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan"
          />
          <div className="flex gap-2">
            <Button variant="ghost" size="sm" disabled={busy || reason.trim().length < 2} onClick={() => run({ status: "dismissed", reason: reason.trim() })}>
              Отправить
            </Button>
            <Button variant="ghost" size="sm" onClick={() => setMode("")}>Отмена</Button>
          </div>
        </div>
      )}
      {err && <p role="alert" className="text-[14px] text-loss">{err}</p>}

      <div className="flex flex-wrap items-center gap-2">
        {!readOnly && (
          <>
            <Button variant="solid" size="sm" arrow={false} disabled={busy} onClick={() => run({ status: "done" })}>Сделано</Button>
            {a.status === "open" ? (
              <Button variant="ghost" size="sm" disabled={busy} onClick={() => setMode(mode === "snooze" ? "" : "snooze")}>Отложить</Button>
            ) : (
              <Button variant="ghost" size="sm" disabled={busy} onClick={() => run({ status: "open" })}>Вернуть в план</Button>
            )}
            <Button variant="ghost" size="sm" disabled={busy} onClick={() => setMode(mode === "dismiss" ? "" : "dismiss")}>Не актуально</Button>
          </>
        )}
        {isPriceRule(a.rule_id) && <Button variant="ghost" size="sm" onClick={onPricing}>Аргументы для повышения цены</Button>}
        <Button variant="ghost" size="sm" onClick={() => setWhy((v) => !v)}>{why ? "Скрыть «почему»" : "Почему?"}</Button>
      </div>
      {why && <Why id={a.id} />}
      {!nested && (a.alternatives?.length ?? 0) > 0 && (
        <details className="rounded-[10px] border border-line p-3" data-testid="alternatives">
          <summary className="cursor-pointer text-[14px] text-ink2">
            Альтернативы: {a.alternatives!.length} (решают ту же задачу, суммы не складываются
            {a.group_effect_rub != null ? `; вся группа – не больше ${rubLabel(a.group_effect_high ?? a.group_effect_rub)} в год` : ""})
          </summary>
          <div className="mt-3 grid gap-3">
            {a.alternatives!.map((alt) => (
              <ActionCard key={alt.id} a={alt} readOnly={readOnly} onChanged={onChanged} onPricing={onPricing} nested />
            ))}
          </div>
        </details>
      )}
    </article>
  );
}

function HistoryItem({ a, readOnly, onChanged }: { a: PlanAction; readOnly: boolean; onChanged: () => void }) {
  const [busy, setBusy] = useState(false);
  return (
    <article className="grid gap-2 rounded-card border border-line bg-glass p-5" data-testid="history-card" data-rule={a.rule_id} aria-label={a.title}>
      <div className="flex flex-wrap items-center gap-2">
        <Chip tone={a.status === "done" ? "gain" : "neutral"}>{a.status === "done" ? "Сделано" : "Не актуально"}</Chip>
        <Chip>{a.category}</Chip>
        <span className="ml-auto text-[13px] text-ink3">{a.closed_at ? fmtDate(a.closed_at.slice(0, 10)) : ""}</span>
      </div>
      <h3 className="text-[17px] font-normal leading-snug">{a.title}</h3>
      <div className="text-[14px] text-ink2">
        {effectLabel(a)}
        {a.status_reason ? ` · причина: ${a.status_reason}` : ""}
      </div>
      {!readOnly && (
        <div>
          <Button
            variant="ghost"
            size="sm"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              try {
                await advice.patch(a.id, { status: "open" });
                onChanged();
              } finally {
                setBusy(false);
              }
            }}
          >
            Вернуть в план
          </Button>
        </div>
      )}
    </article>
  );
}

/** Окно «Аргументы для повышения цены»: два текста с кнопкой копирования, цифры и источники. */
export function PricingModal({ businessId, onClose }: { businessId: number; onClose: () => void }) {
  const [percent, setPercent] = useState("");
  const [data, setData] = useState<PricingArgs | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [copied, setCopied] = useState<"" | "customer" | "b2b">("");
  const [variant, setVariant] = useState<"customer" | "b2b">("customer");
  const ref = useRef<HTMLDivElement>(null);

  const load = useCallback(
    async (p?: number) => {
      setErr(null);
      try {
        setData(await advice.pricing(businessId, p));
      } catch (e) {
        setErr(e instanceof Error ? e.message : "Не удалось подготовить текст");
      }
    },
    [businessId],
  );
  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => {
    ref.current?.focus();
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const text = variant === "customer" ? data?.customer_text : data?.b2b_text;
  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/60 p-4" onClick={onClose}>
      <div
        ref={ref}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-labelledby="pricing-title"
        className="grid max-h-[90vh] w-full max-w-2xl gap-4 overflow-auto rounded-card border border-line bg-surface p-6 focus:outline-none"
        onClick={(e) => e.stopPropagation()}
        data-testid="pricing-modal"
      >
        <div className="flex items-start justify-between gap-4">
          <h2 id="pricing-title" className="text-[22px] tracking-[-0.02em]">Аргументы для повышения цены</h2>
          <Button variant="ghost" size="sm" onClick={onClose} aria-label="Закрыть окно">Закрыть</Button>
        </div>
        {err && <ErrorState message={err} onRetry={() => load()} />}
        {!data && !err && <Skeleton className="h-40 w-full" />}
        {data && !data.available && <p className="text-ink2" data-testid="pricing-unavailable">{data.reason}</p>}
        {data && data.available && (
          <>
            <div className="flex flex-wrap items-end gap-3">
              <div className="flex gap-1" role="group" aria-label="Кому текст">
                <Chip active={variant === "customer"} onClick={() => setVariant("customer")}>Покупателям</Chip>
                <Chip active={variant === "b2b"} onClick={() => setVariant("b2b")}>Партнёрам (B2B)</Chip>
              </div>
              <label className="ml-auto grid gap-1 text-[13px] text-ink3" htmlFor="pr-pct">
                Повышение, %
                <input
                  id="pr-pct"
                  inputMode="decimal"
                  value={percent}
                  placeholder={data.percent ? String(data.percent).replace(".", ",") : ""}
                  onChange={(e) => setPercent(e.target.value)}
                  onBlur={() => {
                    const v = Number(percent.replace(",", "."));
                    if (v > 0 && v <= 50) void load(v);
                  }}
                  className="h-10 w-28 rounded-[10px] border border-line bg-surface2 px-3 text-[15px] text-ink focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan"
                />
              </label>
            </div>
            <p className="whitespace-pre-line rounded-[10px] border border-line bg-surface2 p-4 text-[15px] leading-relaxed" data-testid="pricing-text">{text}</p>
            <div className="flex flex-wrap items-center gap-3">
              <Button
                variant="solid"
                size="sm"
                arrow={false}
                onClick={async () => {
                  if (text && (await copyText(text))) {
                    setCopied(variant);
                    setTimeout(() => setCopied(""), 2500);
                  }
                }}
              >
                Скопировать текст
              </Button>
              {copied === variant && <span role="status" className="text-[14px] text-gain" data-testid="copied">Скопировано</span>}
            </div>
            <div className="text-[13px] text-ink3">
              <div>Источники цифр: {data.sources.join("; ")}.</div>
              {data.disclaimer && <div className="mt-1">{data.disclaimer}</div>}
            </div>
          </>
        )}
      </div>
    </div>
  );
}

export function PlanPage() {
  const { current, loading, openDemo } = useBusiness();
  const id = current?.id;
  const [tab, setTab] = useState<"plan" | "history">("plan");
  const [category, setCategory] = useState("");
  const [pricing, setPricing] = useState(false);
  const [demoBusy, setDemoBusy] = useState(false);
  const res = useAsync(
    (s) => (id ? advice.actions(id, tab, category || undefined, s) : Promise.resolve(null)),
    [id, tab, category],
  );
  const counts = useAsync((s) => (id && tab === "history" ? advice.actions(id, "plan", undefined, s) : Promise.resolve(null)), [id, tab]);
  const reload = res.reload;
  const reloadAll = () => {
    reload();
    counts.reload();
  };

  if (loading) return <Skeleton className="h-64 w-full" />;
  if (!current)
    return (
      <>
        <PageHeader eyebrow="Решения" title="План действий" lead="Варианты решений с оценкой эффекта в рублях, ориентировочным сроком и обоснованием." />
        <EmptyState
          title="Сначала расскажите о бизнесе"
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
          План строится по вашим данным: прогнозу, налогам, сезонности и событиям.
        </EmptyState>
      </>
    );

  const data = res.data;
  const items = data?.items ?? [];
  const planCats = (tab === "plan" ? data : counts.data)?.counts ?? {};
  const cats = (data ?? counts.data)?.categories ?? [];

  return (
    <>
      <PageHeader
        eyebrow={current.name}
        title="План действий"
        lead="Варианты решений с оценкой эффекта в рублях, ориентировочным сроком и обоснованием. Суммы – аналитические оценки по вашим данным и допущениям, а не гарантии. Это информационная аналитика, а не индивидуальная финансовая или инвестиционная рекомендация: решение принимаете вы."
        actions={<Button variant="ghost" size="sm" onClick={() => setPricing(true)}>Аргументы для повышения цены</Button>}
      />
      {current.read_only && <ReadOnlyNote />}
      {tab === "plan" && data?.total_effect_rub != null && (
        <p className="mb-4 text-[15px] text-ink2" data-testid="plan-total">
          Совокупная оценка эффекта по основным направлениям: порядка {rubLabel(data.total_effect_rub)} в год при выполнении допущений. {data.total_note}
        </p>
      )}
      <div className="mb-4 flex flex-wrap items-center gap-2" role="tablist" aria-label="Раздел плана">
        <button
          role="tab"
          aria-selected={tab === "plan"}
          onClick={() => setTab("plan")}
          className={`rounded-full px-4 py-1.5 text-[14px] ${tab === "plan" ? "bg-ink text-bg" : "bg-glass3 text-ink2"}`}
        >
          План
        </button>
        <button
          role="tab"
          aria-selected={tab === "history"}
          onClick={() => setTab("history")}
          className={`rounded-full px-4 py-1.5 text-[14px] ${tab === "history" ? "bg-ink text-bg" : "bg-glass3 text-ink2"}`}
        >
          История
        </button>
      </div>
      {tab === "plan" && cats.length > 0 && (
        <div className="mb-6 flex flex-wrap items-center gap-2" role="group" aria-label="Категория">
          <Chip active={category === ""} onClick={() => setCategory("")}>Все</Chip>
          {cats
            .filter((c) => (planCats[c] ?? 0) > 0 || c === category)
            .map((c) => (
              <Chip key={c} active={category === c} onClick={() => setCategory(c)}>
                {c} · {planCats[c] ?? 0}
              </Chip>
            ))}
        </div>
      )}

      {res.loading && !data ? (
        <div className="grid gap-4"><Skeleton className="h-40 w-full" /><Skeleton className="h-40 w-full" /></div>
      ) : res.error || !data ? (
        <ErrorState message={res.error?.message} onRetry={res.reload} />
      ) : tab === "history" ? (
        items.length === 0 ? (
          <EmptyState title="История пока пуста">Здесь появятся действия, которые вы отметили как сделанные или неактуальные.</EmptyState>
        ) : (
          <div className="grid gap-4" data-testid="history-list">
            {items.map((a) => (
              <HistoryItem key={a.id} a={a} readOnly={current.read_only} onChanged={reloadAll} />
            ))}
          </div>
        )
      ) : items.length === 0 ? (
        <EmptyState title="Пока нет аналитических оценок">
          {category
            ? "В этой категории сейчас нет действий."
            : "Когда появятся данные для прогноза (продажи за 3 и более месяцев) и подходящие условия, здесь появятся варианты решений. Проверьте раздел «Мои данные»."}
        </EmptyState>
      ) : (
        <div className="grid gap-8" data-testid="plan-list">
          {[...URGENCY_ORDER, "отложено" as const].map((u) => {
            const group = items.filter((a) => (u === "отложено" ? a.status === "snoozed" : a.status === "open" && a.urgency === u));
            if (group.length === 0) return null;
            return (
              <section key={u} aria-label={u === "отложено" ? "Отложено" : URGENCY_TITLE[u]} data-testid={`group-${u}`}>
                <div className="mb-3 flex flex-wrap items-baseline gap-3">
                  <h2 className="text-[22px] tracking-[-0.02em]">{u === "отложено" ? "Отложено" : URGENCY_TITLE[u]}</h2>
                  <span className="text-[13px] text-ink3">{u === "отложено" ? "вернутся в план в указанную дату" : URGENCY_HINT[u]}</span>
                </div>
                <div className="grid gap-4">
                  {group.map((a) => (
                    <ActionCard key={a.id} a={a} readOnly={current.read_only} onChanged={reloadAll} onPricing={() => setPricing(true)} />
                  ))}
                </div>
              </section>
            );
          })}
        </div>
      )}
      {data && (
        <GlassCard className="mt-8 text-[13px] text-ink3">
          Приоритет = эффект в рублях × срочность × доверие к данным. Меры господдержки подобраны из справочника, сверенного с официальными страницами
          (проверено {data.support.checked_at}; подтверждено мер: {data.support.verified}). Региональные меры сейчас подтверждены не для всех городов:{" "}
          уточняйте в центре «Мой бизнес» вашего региона.
        </GlassCard>
      )}
      {pricing && <PricingModal businessId={current.id} onClose={() => setPricing(false)} />}
    </>
  );
}
