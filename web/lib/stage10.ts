/** Клиент API этапа 10: уведомления, отчёты, админка, аккаунт, справка. */
import { api, ApiError } from "./api";

export type Notice = {
  id: number;
  business_id: number;
  business: string;
  kind: string;
  group: string;
  severity: string;
  title: string;
  body: string | null;
  amount_rub: number | null;
  action: string | null;
  sources: Record<string, string>[];
  created_at: string | null;
  read: boolean;
};
export type NoticeList = { items: Notice[]; total: number; unread: number; kinds: Record<string, string> };

export type Prefs = {
  channels: { in_app: boolean; email: boolean; telegram: boolean };
  frequency: "instant" | "daily" | "weekly";
  quiet_from: string | null;
  quiet_to: string | null;
  tz_offset_min: number;
  kinds: string[];
  available_kinds: Record<string, string>;
  frequencies: Record<string, string>;
  telegram: { bot_enabled: boolean; linked: boolean; bot_username: string | null };
};
export type PrefsPatch = Partial<Pick<Prefs, "channels" | "frequency" | "quiet_from" | "quiet_to" | "tz_offset_min" | "kinds">>;

export const notifications = {
  list: (q: { kind?: string; unread?: boolean; offset?: number; limit?: number }, signal?: AbortSignal) => {
    const p = new URLSearchParams();
    if (q.kind) p.set("kind", q.kind);
    if (q.unread) p.set("unread", "true");
    p.set("limit", String(q.limit ?? 30));
    p.set("offset", String(q.offset ?? 0));
    return api.get<NoticeList>(`/api/notifications?${p}`, signal);
  },
  unread: (signal?: AbortSignal) => api.get<{ unread: number }>("/api/notifications/unread-count", signal),
  read: (id: number) => api.post<{ ok: boolean; unread: number }>(`/api/notifications/${id}/read`),
  readAll: (kind?: string) => api.post<{ ok: boolean; marked: number; unread: number }>("/api/notifications/read-all", kind ? { kind } : {}),
  prefs: (signal?: AbortSignal) => api.get<Prefs>("/api/me/notifications", signal),
  savePrefs: (b: PrefsPatch) => request<Prefs>("PUT", "/api/me/notifications", b),
  linkTelegram: () => api.post<{ code: string; expires_at: string; bot_username: string | null; command: string; instruction: string }>("/api/me/notifications/telegram/link"),
  unlinkTelegram: () => api.del<Prefs>("/api/me/notifications/telegram"),
};

// PUT в общем клиенте нет – небольшая обёртка с теми же правилами (заголовок защиты от CSRF)
async function request<T>(method: string, path: string, body: unknown): Promise<T> {
  const res = await fetch(path, {
    method,
    headers: { Accept: "application/json", "Content-Type": "application/json", "X-Requested-With": "civion" },
    body: JSON.stringify(body),
    credentials: "same-origin",
  });
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, (data && data.error) || `Ошибка ${res.status}`);
  return data as T;
}

export type ReportItem = {
  id: number;
  business_id: number;
  period: string;
  status: "queued" | "ready" | "failed";
  pages: number | null;
  size_bytes: number | null;
  error: string | null;
  created_at: string | null;
  finished_at: string | null;
};
export const reports = {
  list: (bid: number, signal?: AbortSignal) => api.get<{ items: ReportItem[] }>(`/api/businesses/${bid}/reports`, signal),
  create: (bid: number) => api.post<ReportItem>(`/api/businesses/${bid}/reports`),
  url: (id: number) => `/api/reports/${id}/download`,
};

export type AdminOverview = {
  sources: { source: string; status: string; last_success: string | null; next_expected: string | null; rows: number; series: number; error: string }[] | { error: string };
  runs: { items: { id: number; trigger: string; status: string; started: string; finished: string | null; message: string | null; failed_steps: string[] }[]; failed: { id: number }[] } | { error: string };
  macro_drift: { items: { target: string; model: string; mae: number; prev_mae: number | null; drift: number | null; alert: boolean }[]; latest_run: string | null; previous_run: string | null; warn_share: number } | { error: string };
  jobs: { counts: Record<string, number>; failed: { id: number; kind: string; attempts: number; error: string; finished_at: string | null }[] } | { error: string };
  users: { total: number; active: number; businesses: number; registrations_per_day: { day: string; count: number }[]; items: { id: number; email: string; role: string; is_active: boolean; created_at: string | null }[] } | { error: string };
  generated_at: string;
};
export const admin = {
  overview: (signal?: AbortSignal) => api.get<AdminOverview>("/api/admin/overview", signal),
  retry: (id: number) => api.post<{ ok: boolean }>(`/api/admin/jobs/${id}/retry`),
  setActive: (id: number, active: boolean) => api.patch<{ ok: boolean }>(`/api/admin/users/${id}`, { is_active: active }),
};

export type HelpSection = { id: string; title: string; body: string };
export const help = { get: (signal?: AbortSignal) => api.get<{ guide: HelpSection[]; methodology: HelpSection[] }>("/api/help", signal) };

export const account = {
  remove: (password: string) => request<{ ok: boolean }>("DELETE", "/api/me", { password }),
  exportUrl: "/api/me/export",
  tour: (done: boolean) => api.post<{ ok: boolean }>("/api/me/tour", { done }),
  guest: () => api.post<{ user: { id: number; email: string; role: string } }>("/api/auth/demo"),
};
