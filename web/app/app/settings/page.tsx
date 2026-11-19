"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { useUser } from "@/components/app/AppShell";
import { Chip, GlassCard, PageHeader } from "@/components/ui/primitives";
import { account, notifications, type Prefs } from "@/lib/stage10";
import { useTheme } from "@/lib/theme";
import { useAsync } from "@/lib/useAsync";

const CHANNEL_NAMES: Record<string, string> = { in_app: "В приложении", email: "Почта", telegram: "Telegram" };

function NotificationSettings() {
  const q = useAsync((s) => notifications.prefs(s), []);
  const [p, setP] = useState<Prefs | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [code, setCode] = useState<{ command: string; instruction: string } | null>(null);
  useEffect(() => {
    if (q.data) setP(q.data);
  }, [q.data]);

  if (!p) return <p className="text-ink2">{q.error ? q.error.message : "Загрузка…"}</p>;

  async function save(patch: Parameters<typeof notifications.savePrefs>[0]) {
    setMsg(null);
    try {
      setP(await notifications.savePrefs(patch));
      setMsg({ ok: true, text: "Сохранено" });
    } catch (e) {
      setMsg({ ok: false, text: e instanceof Error ? e.message : "Не удалось сохранить" });
    }
  }
  async function link() {
    setMsg(null);
    try {
      const r = await notifications.linkTelegram();
      setCode({ command: r.command, instruction: r.instruction });
    } catch (e) {
      setMsg({ ok: false, text: e instanceof Error ? e.message : "Не удалось получить код" });
    }
  }
  async function refresh() {
    const r = await notifications.prefs();
    setP(r);
    if (r.telegram.linked) setCode(null);
  }
  async function unlink() {
    setP(await notifications.unlinkTelegram());
    setCode(null);
  }
  const tg = p.telegram;
  return (
    <div className="grid gap-5" data-testid="notification-settings">
      <fieldset className="grid gap-2">
        <legend className="mb-1 text-[14px] text-ink2">Каналы</legend>
        <div className="flex flex-wrap gap-2">
          {(["in_app", "email", "telegram"] as const).map((c) => (
            <label key={c} className="flex cursor-pointer items-center gap-2 rounded-lg border border-line bg-glass px-3 py-2 text-[15px]">
              <input
                type="checkbox"
                checked={p.channels[c]}
                disabled={c === "telegram" && !tg.linked}
                onChange={(e) => save({ channels: { ...p.channels, [c]: e.target.checked } })}
                data-testid={`ch-${c}`}
              />
              {CHANNEL_NAMES[c]}
            </label>
          ))}
        </div>
        {tg.bot_enabled ? (
          tg.linked ? (
            <p className="text-[14px] text-ink2">
              Telegram привязан. <button type="button" className="underline" onClick={unlink}>Отвязать</button>
            </p>
          ) : (
            <div className="grid gap-2 text-[14px] text-ink2">
              <div>
                <button type="button" className="btn btn-ghost btn-sm" onClick={link} data-testid="tg-link">Привязать Telegram</button>
              </div>
              {code && (
                <div className="rounded-lg border border-line bg-glass2 p-3" data-testid="tg-code">
                  <p>{code.instruction}</p>
                  <p className="mt-1">Команда: <code className="rounded bg-glass3 px-1.5 py-0.5">{code.command}</code></p>
                  <button type="button" className="mt-2 underline" onClick={refresh}>Я отправил(а) код</button>
                </div>
              )}
            </div>
          )
        ) : (
          <p className="text-[13px] text-ink3">Telegram-бот пока не подключён администратором: привязка недоступна.</p>
        )}
      </fieldset>

      <div className="grid gap-2">
        <div className="text-[14px] text-ink2">Как часто присылать по почте и в Telegram</div>
        <div className="flex flex-wrap gap-2" role="group" aria-label="Частота">
          {Object.entries(p.frequencies).map(([k, name]) => (
            <Chip key={k} active={p.frequency === k} onClick={() => save({ frequency: k as Prefs["frequency"] })}>{name}</Chip>
          ))}
        </div>
      </div>

      <div className="grid gap-2">
        <div className="text-[14px] text-ink2">Тихие часы (в это время сообщения не отправляются, а ждут конца интервала)</div>
        <div className="flex flex-wrap items-center gap-2">
          <input type="time" aria-label="Тихие часы с" value={p.quiet_from ?? ""} onChange={(e) => save({ quiet_from: e.target.value || null })} className="h-10 rounded-lg border border-line bg-glass px-2 text-ink" />
          <span>до</span>
          <input type="time" aria-label="Тихие часы до" value={p.quiet_to ?? ""} onChange={(e) => save({ quiet_to: e.target.value || null })} className="h-10 rounded-lg border border-line bg-glass px-2 text-ink" />
          <select aria-label="Часовой пояс" value={p.tz_offset_min} onChange={(e) => save({ tz_offset_min: Number(e.target.value) })} className="h-10 rounded-lg border border-line bg-glass px-2 text-ink">
            {[[120, "Калининград UTC+2"], [180, "Москва UTC+3"], [240, "Самара UTC+4"], [300, "Екатеринбург UTC+5"], [360, "Омск UTC+6"], [420, "Новосибирск UTC+7"], [480, "Иркутск UTC+8"], [540, "Якутск UTC+9"], [600, "Владивосток UTC+10"]].map(([v, n]) => (
              <option key={v} value={v}>{n}</option>
            ))}
          </select>
        </div>
      </div>

      <div className="grid gap-2">
        <div className="text-[14px] text-ink2">О чём уведомлять</div>
        <div className="flex flex-wrap gap-2" role="group" aria-label="Виды уведомлений">
          {Object.entries(p.available_kinds).map(([k, name]) => {
            const on = p.kinds.includes(k);
            return <Chip key={k} active={on} onClick={() => save({ kinds: on ? p.kinds.filter((x) => x !== k) : [...p.kinds, k] })}>{name}</Chip>;
          })}
        </div>
      </div>
      <p role="status" className={`min-h-5 text-[14px] ${msg?.ok ? "text-gain" : "text-loss"}`} data-testid="prefs-status">{msg?.text}</p>
    </div>
  );
}

function DangerZone() {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [pwd, setPwd] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function remove() {
    setBusy(true);
    setErr(null);
    try {
      await account.remove(pwd);
      router.replace("/");
      router.refresh();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Не удалось удалить аккаунт");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="grid gap-4">
      <div>
        <a className="btn btn-ghost btn-sm" href={account.exportUrl} download data-testid="export-data">Скачать мои данные (zip)</a>
        <p className="mt-2 text-[13px] text-ink3">Аккаунт, бизнесы, ряды продаж и затрат, уведомления, журнал действий в JSON и CSV.</p>
      </div>
      {!open ? (
        <div>
          <button type="button" className="btn btn-ghost btn-sm text-loss" onClick={() => setOpen(true)} data-testid="delete-open">Удалить аккаунт и все данные</button>
        </div>
      ) : (
        <div className="grid max-w-md gap-2 rounded-lg border border-line p-4" data-testid="delete-form">
          <p className="text-[14px] text-ink2">Будут безвозвратно удалены аккаунт, бизнесы, загруженные файлы, ряды, прогнозы, отчёты и сессии. Введите пароль для подтверждения.</p>
          <label className="text-[14px] text-ink2" htmlFor="del-pwd">Пароль</label>
          <input id="del-pwd" type="password" autoComplete="current-password" value={pwd} onChange={(e) => setPwd(e.target.value)} className="h-11 rounded-lg border border-line bg-glass px-3 text-ink" />
          {err && <p role="alert" className="text-[14px] text-loss">{err}</p>}
          <div className="flex gap-2">
            <button type="button" className="btn btn-ghost btn-sm text-loss" disabled={busy || !pwd} onClick={remove} data-testid="delete-confirm">Удалить навсегда</button>
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => { setOpen(false); setPwd(""); setErr(null); }}>Отмена</button>
          </div>
        </div>
      )}
    </div>
  );
}

export default function SettingsPage() {
  const { user, logout } = useUser();
  const [theme, setTheme] = useTheme();
  const guest = user.role === "guest";
  return (
    <>
      <PageHeader eyebrow="Аккаунт" title="Настройки" lead="Тема, уведомления, ваши данные и выход." />
      <div className="grid max-w-3xl gap-5">
        <GlassCard as="section">
          <h2 className="mb-1 text-[20px]">Тема оформления</h2>
          <p className="mb-4 text-ink2">Тёмная включена по умолчанию; выбор запоминается в этом браузере.</p>
          <div className="flex gap-2" role="group" aria-label="Тема оформления">
            <Chip active={theme === "dark"} onClick={() => setTheme("dark")}>Тёмная</Chip>
            <Chip active={theme === "light"} onClick={() => setTheme("light")}>Светлая</Chip>
          </div>
        </GlassCard>
        <GlassCard as="section">
          <h2 className="mb-3 text-[20px]">Профиль</h2>
          <dl className="grid gap-3 text-[15px] sm:grid-cols-[160px_1fr]">
            <dt className="text-ink3">Почта</dt>
            <dd>{guest ? "Гость (демо)" : user.email}</dd>
            <dt className="text-ink3">Роль</dt>
            <dd>{user.role === "admin" ? "Администратор" : guest ? "Гость" : "Пользователь"}</dd>
          </dl>
          {!guest && (
            <button type="button" className="mt-4 text-[14px] underline text-ink2" onClick={() => account.tour(false).then(() => window.location.assign("/app"))}>
              Показать тур по приложению ещё раз
            </button>
          )}
        </GlassCard>
        {!guest && (
          <>
            <GlassCard as="section">
              <h2 id="notifications" className="mb-3 text-[20px]">Уведомления</h2>
              <NotificationSettings />
            </GlassCard>
            <GlassCard as="section">
              <h2 className="mb-3 text-[20px]">Мои данные</h2>
              <DangerZone />
            </GlassCard>
          </>
        )}
        <div>
          <button type="button" className="btn btn-ghost" onClick={logout}>Выйти из аккаунта</button>
        </div>
      </div>
    </>
  );
}
