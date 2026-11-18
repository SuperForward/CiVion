/** Клиент API бизнеса (этап 5): бизнесы, профиль, загрузки, прогноз, чувствительность, денежный поток, «Пульс». */
import { api, type Point } from "./api";
import type { PlanAction } from "./advice";
import type { EventCard } from "./events";
import type { Seasonality } from "./niches";

export type City = { code: string; name: string; region: string };
export type Onboarding = { step: number; skipped: number[]; done: boolean };
export type Credit = { amount?: number; rate?: number; floating?: boolean; term_months?: number | null };
export type Profile = {
  purchase_ccy: Record<string, number>;
  import_share: number | null;
  competitors_import_share: number | null;
  cost_shares: Record<string, number>;
  credit: Credit;
  cash_balance: number | null;
  cash_balance_at: string | null;
  avg_check: number | null;
};
export type Business = {
  id: number;
  name: string;
  description: string | null;
  city_id: string | null;
  region_code: string | null;
  legal_form: string | null;
  tax_regime: string | null;
  employees: number | null;
  okved_main: string | null;
  okved_extra: string[];
  is_demo: boolean;
  read_only: boolean;
  onboarding: Onboarding;
  profile: Profile;
  uploads_count: number;
};
export type BusinessPatch = Partial<Pick<Business, "name" | "description" | "city_id" | "legal_form" | "tax_regime" | "employees" | "okved_main" | "okved_extra">> & {
  onboarding?: Partial<Onboarding>;
};

export type UploadError = { row: number | null; column: string | null; message: string };
export type UploadItem = {
  id: number;
  kind: string;
  kind_name: string;
  filename: string;
  status: "new" | "processing" | "parsed" | "failed";
  rows: number;
  errors: UploadError[];
  meta: Record<string, unknown>;
  size_bytes: number;
  uploaded_at: string | null;
};

export type BizPoint = { period: string; horizon: number; p10: number; p50: number; p90: number };
export type BizForecastMetric = {
  metric: string;
  method: string;
  history_months: number;
  run_id: string;
  interval_method: "backtest" | "rule";
  seasonality_source: string | null;
  seasonality?: Seasonality | null;
  cpi_adjusted: boolean;
  notes: string[];
  points: BizPoint[];
};
export type BizForecast = {
  business_id: number;
  available: boolean;
  history_months: number;
  last_month: string | null;
  history: Point[];
  history_margin: Point[];
  forecasts: Record<string, BizForecastMetric>;
  data_notes: string[];
  updating: boolean;
  reason?: string;
  honesty?: string;
};

export type Effects = Record<string, Record<string, number>>; // горизонт -> сценарий -> ₽
export type SensFactor = {
  id: string;
  name: string;
  unit: string;
  current: number | null;
  exposure: string;
  driver: Record<string, number | null>;
  effects: Effects;
  available: boolean;
  headline?: string | null;
  note?: string | null;
};
export type Sensitivity = {
  business_id: number;
  available: boolean;
  reason?: string;
  scenarios: string[];
  horizons: number[];
  factors: SensFactor[];
  competitive: {
    effects: Effects;
    available: boolean;
    label: string | null;
    note: string | null;
    own_import_share: number | null;
    comp_import_share: number | null;
  };
  total_cost_effect: Effects;
  net_effect: Effects;
  base: { revenue_month: number; cost_base_month: number; cost_source: string; currency_source: string };
  notes: string[];
  current: { usd: number | null; cny: number | null; eur: number | null; key_rate: number | null; brent: number | null };
  whatif: Record<string, number> | null;
};

export type Cashflow = {
  business_id?: number;
  available: boolean;
  reason?: string;
  months?: string[];
  balance_start?: number;
  balance_at?: string | null;
  prob_gap?: Record<string, number>;
  first_negative_median?: string | null;
  first_negative_p10?: string | null;
  fan?: { p10: number[]; p50: number[]; p90: number[] };
  shortfall_p10?: number;
  paths?: number;
  notes?: string[];
};

export type TopFactor = { id: string; name: string; effects: Record<string, number>; headline: string | null; effect_base: number; worst: number };
export type Pulse = {
  business: { id: number; name: string; is_demo: boolean; city_id: string | null };
  forecast: BizForecast;
  updating: boolean;
  missing: { id: string; text: string; href: string }[];
  freshness: {
    last_data_month: string | null;
    history_months: number;
    uploads: Record<string, number>;
    run_id: string | null;
    cash_balance_at: string | null;
  };
  cashflow: Cashflow;
  top_factors: TopFactor[];
  headlines: string[];
  /** Три самых значимых события недели (этап 8). */
  events?: EventCard[];
  /** Три главных действия недели (этап 9). */
  actions?: PlanAction[];
  sensitivity_notes?: string[];
};

export const biz = {
  cities: (signal?: AbortSignal) => api.get<{ items: City[] }>("/api/cities", signal),
  list: (signal?: AbortSignal) => api.get<{ items: Business[] }>("/api/businesses", signal),
  get: (id: number, signal?: AbortSignal) => api.get<Business>(`/api/businesses/${id}`, signal),
  create: (body: BusinessPatch & { name: string }) => api.post<Business>("/api/businesses", body),
  patch: (id: number, body: BusinessPatch) => api.patch<Business>(`/api/businesses/${id}`, body),
  patchProfile: (id: number, body: Partial<Profile>) => api.patch<Profile>(`/api/businesses/${id}/profile`, body),
  openDemo: () => api.post<Business>("/api/demo"),
  uploads: (id: number, signal?: AbortSignal) => api.get<{ items: UploadItem[] }>(`/api/businesses/${id}/uploads`, signal),
  upload: (id: number, file: File) => {
    const f = new FormData();
    f.append("file", file);
    return api.postForm<{ upload: UploadItem; duplicate: boolean }>(`/api/businesses/${id}/uploads`, f);
  },
  deleteUpload: (id: number, uploadId: number) => api.del<{ ok: boolean }>(`/api/businesses/${id}/uploads/${uploadId}`),
  forecast: (id: number, signal?: AbortSignal) => api.get<BizForecast>(`/api/businesses/${id}/forecast`, signal),
  sensitivity: (id: number, whatif?: Record<string, number>, signal?: AbortSignal) => {
    const q =
      whatif && Object.keys(whatif).length
        ? "?" + new URLSearchParams(Object.entries(whatif).map(([k, v]) => [k, String(v)])).toString()
        : "";
    return api.get<Sensitivity>(`/api/businesses/${id}/sensitivity${q}`, signal);
  },
  cashflow: (id: number, signal?: AbortSignal) => api.get<Cashflow>(`/api/businesses/${id}/cashflow`, signal),
  pulse: (id: number, signal?: AbortSignal) => api.get<Pulse>(`/api/businesses/${id}/pulse`, signal),
};

/** Деньги: «1 234 567 ₽», с знаком – «+1 234 ₽ / −1 234 ₽». */
export function fmtRub(v: number | null | undefined, signed = false): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const n = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 0 }).format(Math.abs(Math.round(v)));
  const sign = signed ? (v > 0 ? "+" : v < 0 ? "−" : "") : v < 0 ? "−" : "";
  return `${sign}${n} ₽`;
}

export function fmtMln(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const a = Math.abs(v);
  if (a >= 1e6) return `${v < 0 ? "−" : ""}${new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 }).format(a / 1e6)} млн ₽`;
  return fmtRub(v);
}

export const STATUS_LABEL: Record<UploadItem["status"], string> = {
  new: "в очереди",
  processing: "обрабатывается",
  parsed: "обработан",
  failed: "ошибка",
};
