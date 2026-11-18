/** Клиент API событий (этап 8): лента с фильтрами и курсором, карточка события, «Пульс». */
import { api } from "./api";

export type EventSource = { source: string; url: string };
export type EventImpact = {
  text: string;
  quantified: boolean;
  amount_rub: number | null;
  assumption: string | null;
  factor?: string | null;
};
export type EventCard = {
  id: string;
  title: string;
  url: string;
  published_at: string;
  source: string;
  sources: EventSource[];
  kind: string;
  kind_name: string;
  kind_prob: number;
  regions: { code: string; name: string }[];
  okveds: string[];
  sign: -1 | 0 | 1;
  strength: 0 | 1 | 2 | 3;
  confidence: number;
  relevance?: number;
  impact?: EventImpact;
};
export type EventFeed = {
  items: EventCard[];
  next_cursor: string | null;
  total: number;
  facets: { kinds: { id: string; name: string; n: number }[]; regions: { code: string; name: string; n: number }[] };
  business_id: number | null;
  window_days: number;
};
export type EventQuery = { kind?: string; region?: string; q?: string; cursor?: string; limit?: number; sort?: "time" | "relevance" };

export const events = {
  feed: (businessId: number | null | undefined, query: EventQuery = {}, signal?: AbortSignal) => {
    const p = new URLSearchParams();
    if (businessId) p.set("business_id", String(businessId));
    for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== "") p.set(k, String(v));
    return api.get<EventFeed>(`/api/events?${p.toString()}`, signal);
  },
};

const SOURCE_NAMES: Record<string, string> = {
  interfax: "Интерфакс",
  rbc: "РБК",
  kommersant: "Коммерсантъ",
  tass: "ТАСС",
  lenta: "Lenta.ru",
  vedomosti: "Ведомости",
  gdelt: "GDELT",
  "pravo.gov.ru": "pravo.gov.ru",
  "налоговые законы": "Налоговые законы",
};

export function sourceName(s: string): string {
  return SOURCE_NAMES[s] ?? (s.startsWith("tg:") ? `Telegram: ${s.slice(3)}` : s);
}

export const SIGN_LABEL: Record<number, string> = { 1: "скорее плюс", 0: "нейтрально", [-1]: "скорее минус" };

/** «2 ч назад», «вчера, 14:05», «18 ноя». */
export function fmtAgo(iso: string, now = Date.now()): string {
  const t = new Date(iso).getTime();
  const min = Math.max(0, Math.round((now - t) / 60000));
  if (min < 60) return min <= 1 ? "только что" : `${min} мин назад`;
  const h = Math.round(min / 60);
  if (h < 24) return `${h} ч назад`;
  const d = new Date(iso);
  const days = Math.round(h / 24);
  const hhmm = d.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
  if (days === 1) return `вчера, ${hhmm}`;
  return d.toLocaleDateString("ru-RU", { day: "numeric", month: "short" }) + `, ${hhmm}`;
}
