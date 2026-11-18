"use client";

import { useUser } from "@/components/app/AppShell";
import { Chip, GlassCard, PageHeader } from "@/components/ui/primitives";
import { useTheme } from "@/lib/theme";

export default function SettingsPage() {
  const { user, logout } = useUser();
  const [theme, setTheme] = useTheme();
  return (
    <>
      <PageHeader eyebrow="Аккаунт" title="Настройки" lead="Тема оформления, профиль и выход." />
      <div className="grid max-w-3xl gap-5">
        <GlassCard as="section">
          <h2 className="mb-1 text-[20px]">Тема оформления</h2>
          <p className="mb-4 text-ink2">Тёмная включена по умолчанию; выбор запоминается в этом браузере.</p>
          <div className="flex gap-2" role="group" aria-label="Тема оформления">
            <Chip active={theme === "dark"} onClick={() => setTheme("dark")}>
              Тёмная
            </Chip>
            <Chip active={theme === "light"} onClick={() => setTheme("light")}>
              Светлая
            </Chip>
          </div>
        </GlassCard>
        <GlassCard as="section">
          <h2 className="mb-3 text-[20px]">Профиль</h2>
          <dl className="grid gap-3 text-[15px] sm:grid-cols-[160px_1fr]">
            <dt className="text-ink3">Почта</dt>
            <dd>{user.email}</dd>
            <dt className="text-ink3">Роль</dt>
            <dd>{user.role === "admin" ? "Администратор" : "Пользователь"}</dd>
          </dl>
          <p className="mt-4 text-[14px] text-ink3">Смена пароля и данные бизнеса появятся в следующих этапах.</p>
        </GlassCard>
        <div>
          <button type="button" className="btn btn-ghost" onClick={logout}>
            Выйти из аккаунта
          </button>
        </div>
      </div>
    </>
  );
}
