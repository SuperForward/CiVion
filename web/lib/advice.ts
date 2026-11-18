/** Клиент API рекомендаций (этап 9): план действий, «почему», аргументы для повышения цены. */
import { api } from "./api";

export type ActionStatus = "open" | "done" | "snoozed" | "dismissed" | "obsolete";
export type Urgency = "сейчас" | "в этом месяце" | "в квартале";

export type PlanAction = {
  id: number;
  business_id: number;
  rule_id: string;
  category: string;
  urgency: Urgency;
  title: string;
  text: string | null;
  status: ActionStatus;
  effect_rub: number | null;
  effect_low: number | null;
  effect_high: number | null;
  due: string | null;
  priority: number | null;
  confidence: number | null;
  snoozed_until: string | null;
  status_reason: string | null;
  created_at: string | null;
  closed_at: string | null;
  effect_note: string | null;
  /** Группа альтернатив: главное действие хранит остальные в alternatives; эффект группы – максимум, а не сумма. */
  overlap_group?: string | null;
  alternatives?: PlanAction[];
  group_effect_rub?: number | null;
  group_effect_low?: number | null;
  group_effect_high?: number | null;
};

export type SupportStats = {
  total: number;
  verified: number;
  unverified: number;
  checked_at: string;
  regions_verified: string[];
  regions_not_covered: string[];
};

export type PlanResponse = {
  business_id: number;
  view: "plan" | "history";
  items: PlanAction[];
  categories: string[];
  counts: Record<string, number>;
  urgencies: Urgency[];
  support: SupportStats;
  /** Оценка: сумма по главным действиям групп (альтернативы не прибавляются). */
  total_effect_rub?: number | null;
  total_note?: string;
};

export type ExplainFact = { key: string; label: string; value: unknown; display: string; source: string };
export type Explain = {
  action: PlanAction;
  facts: ExplainFact[];
  confidence: { rule: number; data: number; data_note: string; total: number } | null;
  effect_formula: string | string[] | null;
  effect_note: string | null;
  priority: number | null;
  how: string;
};

export type PricingArgs = {
  available: boolean;
  reason?: string;
  percent: number | null;
  customer_text?: string;
  b2b_text?: string;
  effective?: string;
  numbers: Record<string, number>;
  reasons: { id: string; text: string; source: string }[];
  sources: string[];
  disclaimer?: string;
};

export const advice = {
  actions: (businessId: number, view: "plan" | "history", category?: string, signal?: AbortSignal) => {
    const p = new URLSearchParams({ view });
    if (category) p.set("category", category);
    return api.get<PlanResponse>(`/api/businesses/${businessId}/actions?${p.toString()}`, signal);
  },
  patch: (id: number, body: { status: "done" | "snoozed" | "dismissed" | "open"; until?: string; reason?: string }) =>
    api.patch<PlanAction>(`/api/actions/${id}`, body),
  explain: (id: number, signal?: AbortSignal) => api.get<Explain>(`/api/actions/${id}/explain`, signal),
  pricing: (businessId: number, percent?: number) =>
    api.post<PricingArgs>(`/api/businesses/${businessId}/pricing-arguments`, percent ? { percent } : {}),
};

export const URGENCY_ORDER: Urgency[] = ["сейчас", "в этом месяце", "в квартале"];

const rub = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 0 });

/** «от 36 300 до 84 700 ₽ в год» / «около 100 000 ₽» / «в рублях не оценить». */
export function effectLabel(a: Pick<PlanAction, "effect_low" | "effect_high">): string {
  const { effect_low: lo, effect_high: hi } = a;
  if (lo === null || hi === null) return "в рублях не оценить";
  if (hi - lo <= Math.max(1000, 0.08 * hi)) return `около ${rub.format((lo + hi) / 2)} ₽ в год`;
  return `от ${rub.format(lo)} до ${rub.format(hi)} ₽ в год`;
}

export function rubLabel(v: number): string {
  return `${rub.format(v)} ₽`;
}

export function addDays(days: number): string {
  const d = new Date();
  d.setDate(d.getDate() + days);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}
