"use client";

import { useState } from "react";
import { admin, type AdminOverview } from "@/lib/stage10";
import { useAsync } from "@/lib/useAsync";
import { Chip, ErrorState, GlassCard, SkeletonText } from "@/components/ui/primitives";

type Err = { error: string };
const isErr = (v: unknown): v is Err => !!v && typeof v === "object" && "error" in (v as object);
const SRC_TONE: Record<string, "gain" | "warn" | "loss" | "neutral"> = { ok: "gain", late: "warn", failing: "loss", disabled: "neutral" };
const SRC_NAME: Record<string, string> = { ok: "актуально", late: "запаздывает", failing: "сбой", disabled: "выключен" };
const dt = (s: string | null | undefined) => (s ? s.replace("T", " ").slice(0, 16) : "—");

function Section({ title, children, id }: { title: string; children: React.ReactNode; id: string }) {
  return (
    <GlassCard as="section" className="overflow-x-auto">
      <h2 id={id} className="mb-3 text-[20px]">{title}</h2>
      {children}
    </GlassCard>
  );
}
function Broken({ e }: { e: Err }) {
  return <p className="text-[14px] text-loss">Раздел не загрузился: {e.error}</p>;
}
const th = "px-2 py-2 text-left text-[12px] font-normal uppercase tracking-wide text-ink3";
const td = "px-2 py-2 align-top text-[14px] border-t border-line";

export function AdminPanel() {
  const q = useAsync((s) => admin.overview(s), []);
  const [msg, setMsg] = useState<string | null>(null);
  if (q.loading && !q.data) return <SkeletonText lines={6} />;
  if (q.error || !q.data) return <ErrorState message={q.error?.message} onRetry={q.reload} />;
  const d: AdminOverview = q.data;

  async function act(fn: () => Promise<unknown>) {
    setMsg(null);
    try {
      await fn();
      q.reload();
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "Не удалось выполнить действие");
    }
  }

  return (
    <div className="grid gap-5" data-testid="admin-panel">
      {msg && <p role="alert" className="text-[14px] text-loss">{msg}</p>}
      <Section title="Свежесть источников данных" id="adm-sources">
        {isErr(d.sources) ? <Broken e={d.sources} /> : (
          <table className="w-full min-w-[640px]" data-testid="admin-sources">
            <thead><tr><th className={th}>Источник</th><th className={th}>Статус</th><th className={th}>Последний успех</th><th className={th}>Ждём новое</th><th className={th}>Рядов</th><th className={th}>Ошибка</th></tr></thead>
            <tbody>
              {d.sources.map((s) => (
                <tr key={s.source}>
                  <td className={td}>{s.source}</td>
                  <td className={td}><Chip tone={SRC_TONE[s.status] ?? "neutral"}>{SRC_NAME[s.status] ?? s.status}</Chip></td>
                  <td className={td}>{dt(s.last_success)}</td>
                  <td className={td}>{(s.next_expected ?? "—").slice(0, 10)}</td>
                  <td className={td}>{s.series}</td>
                  <td className={`${td} max-w-[280px] text-ink3`}>{s.error || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Section>

      <Section title="Запуски воркера и сбои" id="adm-runs">
        {isErr(d.runs) ? <Broken e={d.runs} /> : d.runs.items.length === 0 ? <p className="text-ink2">Запусков пока не было.</p> : (
          <table className="w-full min-w-[560px]">
            <thead><tr><th className={th}>№</th><th className={th}>Начало</th><th className={th}>Как</th><th className={th}>Статус</th><th className={th}>Сообщение / упавшие шаги</th></tr></thead>
            <tbody>
              {d.runs.items.map((r) => (
                <tr key={r.id}>
                  <td className={td}>{r.id}</td><td className={td}>{dt(r.started)}</td><td className={td}>{r.trigger}</td>
                  <td className={td}><Chip tone={r.status === "ok" ? "gain" : r.status === "warning" ? "warn" : "loss"}>{r.status}</Chip></td>
                  <td className={`${td} text-ink3`}>{r.failed_steps.length ? `шаги: ${r.failed_steps.join(", ")}. ` : ""}{r.message ?? ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Section>

      <Section title="Точность макромоделей: последний запуск и предыдущий" id="adm-drift">
        {isErr(d.macro_drift) ? <Broken e={d.macro_drift} /> : d.macro_drift.items.length === 0 ? <p className="text-ink2">Метрик моделей пока нет.</p> : (
          <>
            <p className="mb-2 text-[13px] text-ink3">MAE лучшей модели на горизонте 1 месяц. Запуск: {d.macro_drift.latest_run}; предыдущий: {d.macro_drift.previous_run ?? "нет"}. Тревога – рост ошибки больше {Math.round(d.macro_drift.warn_share * 100)}%.</p>
            <table className="w-full min-w-[520px]" data-testid="admin-drift">
              <thead><tr><th className={th}>Цель</th><th className={th}>Модель</th><th className={th}>MAE сейчас</th><th className={th}>MAE раньше</th><th className={th}>Изменение</th></tr></thead>
              <tbody>
                {d.macro_drift.items.map((m) => (
                  <tr key={m.target}>
                    <td className={td}>{m.target}</td><td className={td}>{m.model}</td><td className={td}>{m.mae.toPrecision(3)}</td>
                    <td className={td}>{m.prev_mae == null ? "—" : m.prev_mae.toPrecision(3)}</td>
                    <td className={td}>{m.drift == null ? "—" : <Chip tone={m.alert ? "loss" : "neutral"}>{m.drift > 0 ? "+" : ""}{(m.drift * 100).toFixed(1)}%</Chip>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </Section>

      <Section title="Очередь задач" id="adm-jobs">
        {isErr(d.jobs) ? <Broken e={d.jobs} /> : (
          <>
            <div className="mb-3 flex flex-wrap gap-2" data-testid="admin-jobs-counts">
              {Object.entries(d.jobs.counts).map(([k, v]) => <Chip key={k} tone={k === "failed" && v > 0 ? "loss" : "neutral"}>{k}: {v}</Chip>)}
            </div>
            {d.jobs.failed.length === 0 ? <p className="text-ink2">Упавших задач нет.</p> : (
              <table className="w-full min-w-[560px]">
                <thead><tr><th className={th}>№</th><th className={th}>Вид</th><th className={th}>Попыток</th><th className={th}>Ошибка</th><th className={th} /></tr></thead>
                <tbody>
                  {d.jobs.failed.map((j) => (
                    <tr key={j.id}>
                      <td className={td}>{j.id}</td><td className={td}>{j.kind}</td><td className={td}>{j.attempts}</td>
                      <td className={`${td} max-w-[360px] break-words text-ink3`}>{j.error}</td>
                      <td className={td}><button type="button" className="btn btn-ghost btn-sm" onClick={() => act(() => admin.retry(j.id))}>Повторить</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </>
        )}
      </Section>

      <Section title="Пользователи" id="adm-users">
        {isErr(d.users) ? <Broken e={d.users} /> : (
          <>
            <div className="mb-3 flex flex-wrap gap-2" data-testid="admin-users-counts">
              <Chip>всего: {d.users.total}</Chip><Chip>активных: {d.users.active}</Chip><Chip>бизнесов: {d.users.businesses}</Chip>
              <Chip>регистраций за 30 дней: {d.users.registrations_per_day.reduce((a, b) => a + b.count, 0)}</Chip>
            </div>
            {d.users.registrations_per_day.length > 0 && (
              <p className="mb-3 text-[13px] text-ink3">По дням: {d.users.registrations_per_day.map((r) => `${r.day.slice(5)}: ${r.count}`).join(", ")}</p>
            )}
            <table className="w-full min-w-[520px]">
              <thead><tr><th className={th}>Почта</th><th className={th}>Роль</th><th className={th}>Регистрация</th><th className={th}>Статус</th><th className={th} /></tr></thead>
              <tbody>
                {d.users.items.map((u) => (
                  <tr key={u.id}>
                    <td className={td}>{u.email}</td><td className={td}>{u.role}</td><td className={td}>{(u.created_at ?? "").slice(0, 10)}</td>
                    <td className={td}><Chip tone={u.is_active ? "gain" : "loss"}>{u.is_active ? "активен" : "отключён"}</Chip></td>
                    <td className={td}>
                      <button type="button" className="btn btn-ghost btn-sm" onClick={() => act(() => admin.setActive(u.id, !u.is_active))}>
                        {u.is_active ? "Отключить" : "Включить"}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </Section>
    </div>
  );
}
