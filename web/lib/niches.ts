/** Клиент API ниш (этап 6): подбор ОКВЭД, карточка ниши, карта ниш. */
import { api } from "./api";

export type MatchItem = { okved: string; name: string; label: string; score: number; matched: string };
export type MatchResult = { mode: "hybrid" | "lexical"; items: MatchItem[] };

export type SeasonSource = { kind: "trends" | "events" | "weather" | "own"; label: string; detail: string; weight: number };
export type SeasonEvent = { id: string; name: string; months: number[]; uplift: number };
export type Seasonality = {
  factors: number[];
  peak_months: number[];
  trough_months: number[];
  sources: SeasonSource[];
  confidence: "none" | "low" | "medium" | "high";
  source: string;
  own_weight: number;
  flat: boolean;
  events?: SeasonEvent[];
  used_in_forecast?: boolean;
};

export type NicheIndex = { id: string; name: string; value: number; explanation: string; phase?: string };
export type Competition = {
  count: number;
  per_10k: number;
  percentile: number;
  regions_compared: number;
  new_last_12m: number;
  yoy: number | null;
  snapshot: string;
  prev_snapshot: string | null;
};
export type Adjacent = { okved: string; name: string; score: number; reason: string };
export type NicheCard = {
  okved: string;
  name: string;
  label: string;
  section: string;
  section_name: string;
  city: string;
  city_name: string;
  current_month: number;
  indices: NicheIndex[];
  seasonality: Seasonality;
  adjacent: Adjacent[];
  competition: Competition | null;
  links: {
    sber_category: string;
    sber_category_name: string;
    cpi_output: string[];
    cpi_input: string[];
    costs: Record<string, number>;
    import_intensity: number;
    justification: string;
  } | null;
  computed: boolean;
  hint: string | null;
  pricing_window_personal?: { value: number; explanation: string } | null;
};
export type MapItem = {
  okved: string;
  name: string;
  label: string;
  terms: string;
  section: string;
  demand: number;
  margin_pressure: number;
  competition: number;
  pricing_window: number;
  season_phase: number;
  count: number;
  per_10k: number;
};
export type NicheMap = { city: string; city_name: string; items: MapItem[]; empty: boolean; hint: string | null };

export const niches = {
  match: (text: string) => api.post<MatchResult>("/api/niches/match", { text }),
  card: (code: string, city: string, businessId?: number | null, signal?: AbortSignal) =>
    api.get<NicheCard>(`/api/niches/${encodeURIComponent(code)}?city=${encodeURIComponent(city)}${businessId ? `&business_id=${businessId}` : ""}`, signal),
  map: (city: string, signal?: AbortSignal) => api.get<NicheMap>(`/api/niches/map?city=${encodeURIComponent(city)}`, signal),
};

export const MONTHS_SHORT = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"];
export const MONTHS_FULL = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"];

export const CONFIDENCE: Record<Seasonality["confidence"], string> = {
  none: "нет данных",
  low: "низкая: приоры эксперта",
  medium: "средняя",
  high: "высокая",
};

export function monthList(ms: number[]): string {
  return ms.length ? ms.map((m) => MONTHS_FULL[m - 1]).join(", ") : "нет выраженных";
}
