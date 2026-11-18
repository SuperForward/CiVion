/** Клиент API налогов (этап 7): сравнение режимов бизнеса, справочник правил, очередь изменений НК (админ). */
import { api } from "./api";

export type TaxLine = { id: string; label: string; amount: number; norm: string; note: string };
export type TaxRow = {
  id: string;
  legal_form: "ИП" | "ООО";
  regime: string;
  eligible: boolean;
  needs_input: boolean;
  total: number | null;
  reasons: string[];
  components: { tax?: number; vat?: number; owner_contrib?: number; payroll_contrib?: number };
  lines: TaxLine[];
  variant: string | null;
  notes: string[];
  params_used: string[];
  unverified: string[];
};
export type TaxRecommendation = {
  id: string;
  legal_form: string;
  regime: string;
  total: number;
  variant: string | null;
  saving_vs_current: number | null;
  current_id: string | null;
  current_total: number | null;
};
export type TaxThreshold = {
  id: string;
  title: string;
  threshold: number;
  norm: string;
  source_url: string;
  verified: boolean;
  crossing_month: string | null;
  months_from_now: number | null;
  already: boolean;
  consequence: string | null;
  impact_note?: string | null;
  note?: string;
  year_to_date_end: number;
};
export type TaxEvent = {
  date: string;
  nominal: string;
  moved: boolean;
  title: string;
  kind: string;
  regimes: string[];
  form: string | null;
  norm: string;
  source_url: string;
  verified: boolean;
};
export type TaxDecision = {
  year: number;
  signal: boolean;
  saving?: number;
  saving_share?: number;
  rule_id?: string;
  current: { id: string; total: number | null; eligible: boolean | null };
  alternative?: { id: string; legal_form: string; regime: string; total: number; variant: string | null };
  plan?: { steps: string[]; deadline: string | null; norm: string; source_url: string };
  disclaimer: string;
  reason?: string;
};
export type TaxInputs = {
  year: number;
  revenue: number;
  expenses: number;
  payroll: number;
  employees: number;
  activity: string;
  input_vat_share: number;
  patent_cost: number | null;
};
export type BusinessTaxes = {
  business_id: number;
  year: number;
  available: boolean;
  reason?: string;
  disclaimer: string;
  current: { legal_form: string | null; regime: string | null };
  inputs?: TaxInputs;
  meta?: { assumptions: string[]; revenue_source: string; annual_revenue: number; cost_source: string };
  comparison?: TaxRow[];
  recommendation?: TaxRecommendation | null;
  notes?: string[];
  unverified_used?: string[];
  thresholds?: TaxThreshold[];
  calendar: TaxEvent[];
  decision?: TaxDecision | null;
};
export type RuleParam = {
  id: string;
  group: string;
  key: string;
  value: unknown;
  unit: string;
  valid_from: string;
  valid_to: string;
  norm: string;
  source_url: string;
  verified: boolean;
  note?: string;
};
export type TaxRules = { year: number; items: RuleParam[]; total: number; verified: number; disclaimer: string };
export type Review = {
  id: number;
  kind: "law" | "bill";
  ref: string;
  number: string | null;
  title: string;
  published_on: string | null;
  url: string | null;
  status: "new" | "reviewed" | "applied" | "ignored";
  reviewer: string | null;
  note: string | null;
  reviewed_at: string | null;
};
export type ReviewList = { items: Review[]; counts: Record<Review["status"], number> };

export const REVIEW_STATUS: Record<Review["status"], string> = { new: "новое", reviewed: "рассмотрено", applied: "применено", ignored: "игнорировать" };

export const taxes = {
  business: (id: number, year?: number, extra?: Record<string, string | number>, signal?: AbortSignal) => {
    const p = new URLSearchParams();
    if (year) p.set("year", String(year));
    for (const [k, v] of Object.entries(extra ?? {})) p.set(k, String(v));
    const q = p.toString();
    return api.get<BusinessTaxes>(`/api/businesses/${id}/taxes${q ? "?" + q : ""}`, signal);
  },
  rules: (year: number, signal?: AbortSignal) => api.get<TaxRules>(`/api/tax/rules?year=${year}`, signal),
  reviews: (status?: string, signal?: AbortSignal) =>
    api.get<ReviewList>(`/api/admin/tax-reviews${status ? `?status=${status}` : ""}`, signal),
  review: (id: number, body: { status?: string; note?: string }) => api.patch<Review>(`/api/admin/tax-reviews/${id}`, body),
  syncReviews: () => api.post<{ ok: boolean; queued: boolean }>("/api/admin/tax-reviews/sync"),
};
