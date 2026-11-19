/** Небольшой типизированный клиент API. Запросы идут на тот же origin (/api/* проксируется на FastAPI). */

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

type Json = Record<string, unknown> | unknown[];

async function request<T>(method: string, path: string, body?: Json | FormData, signal?: AbortSignal): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  const isForm = typeof FormData !== "undefined" && body instanceof FormData;
  if (method !== "GET") {
    headers["X-Requested-With"] = "civion"; // защита от CSRF: сервер проверяет заголовок
    if (body !== undefined && !isForm) headers["Content-Type"] = "application/json";
  }
  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers,
      body: body === undefined ? undefined : isForm ? (body as FormData) : JSON.stringify(body),
      credentials: "same-origin",
      signal,
    });
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") throw e;
    throw new ApiError(0, "Нет связи с сервером. Проверьте подключение и повторите.");
  }
  let data: unknown = null;
  const text = await res.text();
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }
  if (!res.ok) {
    const fromBody =
      data && typeof data === "object" && "error" in data && typeof (data as { error: unknown }).error === "string"
        ? (data as { error: string }).error
        : null;
    const msg = fromBody ?? (res.status >= 500 ? "Сервер временно недоступен. Повторите чуть позже." : `Ошибка ${res.status}`);
    throw new ApiError(res.status, msg);
  }
  return data as T;
}

export const api = {
  get: <T>(path: string, signal?: AbortSignal) => request<T>("GET", path, undefined, signal),
  post: <T>(path: string, body?: Json) => request<T>("POST", path, body ?? {}),
  patch: <T>(path: string, body: Json) => request<T>("PATCH", path, body),
  del: <T>(path: string) => request<T>("DELETE", path),
  postForm: <T>(path: string, form: FormData) => request<T>("POST", path, form),
};

/* ---------- типы ответов ---------- */

export type User = { id: number; email: string; role: "user" | "admin" | "guest" | string; tour_done?: boolean };

export const auth = {
  me: (signal?: AbortSignal) => api.get<{ user: User }>("/api/auth/me", signal),
  login: (email: string, password: string) => api.post<{ user: User }>("/api/auth/login", { email, password }),
  register: (email: string, password: string, consent: boolean) =>
    api.post<{ user: User }>("/api/auth/register", { email, password, consent }),
  logout: () => api.post<{ ok: boolean }>("/api/auth/logout"),
  forgot: (email: string) => api.post<{ ok: boolean; message: string }>("/api/auth/password/forgot", { email }),
  reset: (token: string, password: string) =>
    api.post<{ ok: boolean; message: string }>("/api/auth/password/reset", { token, password }),
};

export type MacroTarget = {
  id: string;
  name: string;
  level: "country" | "region";
  freq: string;
  kind: "forecast" | "scenario";
  unit: string;
  source: string;
  enabled: boolean;
  horizons: number[];
  models: string[];
  last_period?: string | null;
  updated_at?: string | null;
  entities?: number;
  next_expected_at?: string | null;
  freshness?: "актуально" | "просрочено" | "нет данных";
  age_days?: number;
  has_forecast?: boolean;
  has_scenarios?: boolean;
  reason?: string;
};

export type Point = { period: string; value: number | null };
export type FcPoint = { horizon: number; period: string; p10: number | null; p50: number | null; p90: number | null };
export type Metric = {
  target_id: string;
  model: string;
  horizon: number;
  mae: number | null;
  wape: number | null;
  mase: number | null;
  coverage80: number | null;
  n_points: number | null;
  rel_prophet: number | null;
  window: string;
};

export type MacroForecast = {
  id: string;
  name: string;
  enabled: boolean;
  level?: "country" | "region";
  entity?: string;
  entity_name?: string;
  unit?: string;
  source?: string;
  data_updated_at?: string | null;
  last_period?: string | null;
  forecast_origin?: string | null;
  run_id?: string | null;
  reason?: string;
  history: Point[];
  forecast: FcPoint[];
  models?: Record<string, FcPoint[]>;
  metrics: Metric[];
  note?: string;
};

export type ScenarioSeries = { method: string; points: Point[] };
export type MacroScenarios = {
  id: string;
  name: string;
  unit: string;
  source: string;
  label: string;
  last_value: number | null;
  last_date: string | null;
  run_id: string;
  scenarios: Record<string, ScenarioSeries>;
};

export type Entity = { entity: string; name: string };

export const macro = {
  targets: (signal?: AbortSignal) =>
    api.get<{ items: MacroTarget[]; n_enabled: number; n_disabled: number }>("/api/macro/targets", signal),
  forecast: (id: string, entity?: string, signal?: AbortSignal) =>
    api.get<MacroForecast>(
      `/api/macro/forecast/${encodeURIComponent(id)}${entity ? `?entity=${encodeURIComponent(entity)}` : ""}`,
      signal,
    ),
  scenarios: (id: string, signal?: AbortSignal) =>
    api.get<MacroScenarios>(`/api/macro/scenarios/${encodeURIComponent(id)}`, signal),
  entities: (id: string, signal?: AbortSignal) =>
    api.get<Entity[]>(`/api/macro/entities/${encodeURIComponent(id)}`, signal),
};
