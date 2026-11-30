"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { ApiError, auth, type User } from "@/lib/api";
import { NAV, NAV_ADMIN, NAV_SETTINGS, type NavItem } from "@/lib/nav";
import { useTheme } from "@/lib/theme";
import { useAsync } from "@/lib/useAsync";
import { ErrorState, Skeleton } from "@/components/ui/primitives";
import { Icon } from "./Icon";
import { BusinessProvider } from "./BusinessProvider";
import { BusinessSwitcher } from "./BusinessSwitcher";
import { Bell } from "@/components/stage10/bell";
import { Tour } from "@/components/stage10/Tour";

const UserCtx = createContext<{ user: User; logout: () => Promise<void> } | null>(null);

export function useUser() {
  const v = useContext(UserCtx);
  if (!v) throw new Error("useUser вне AppShell");
  return v;
}

function isActive(pathname: string, href: string) {
  return href === "/app" ? pathname === "/app" : pathname === href || pathname.startsWith(href + "/");
}

function ShellSkeleton() {
  return (
    <div className="flex min-h-screen" role="status" aria-label="Загрузка приложения">
      <div className="hidden w-[248px] shrink-0 border-r border-line p-4 md:block">
        <Skeleton className="mb-6 h-8 w-28" />
        {Array.from({ length: 8 }, (_, i) => (
          <Skeleton key={i} className="mb-2 h-10 w-full" />
        ))}
      </div>
      <div className="flex-1 p-8">
        <Skeleton className="mb-6 h-10 w-64" />
        <Skeleton className="h-64 w-full" />
      </div>
    </div>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const me = useAsync((s) => auth.me(s), []);

  const unauthorized = me.error instanceof ApiError && me.error.status === 401;
  useEffect(() => {
    if (unauthorized) router.replace(`/login?next=${encodeURIComponent(pathname)}`);
  }, [unauthorized, router, pathname]);

  const logout = useCallback(async () => {
    try {
      await auth.logout();
    } finally {
      router.replace("/login");
      router.refresh();
    }
  }, [router]);

  if (me.loading && !me.data) return <ShellSkeleton />;
  if (unauthorized) return <ShellSkeleton />;
  if (me.error || !me.data)
    return (
      <div className="grid min-h-screen place-items-center p-6">
        <div className="w-full max-w-lg">
          <ErrorState title="Не удалось открыть приложение" message={me.error?.message} onRetry={me.reload} />
        </div>
      </div>
    );

  return (
    <UserCtx.Provider value={{ user: me.data.user, logout }}>
      <BusinessProvider>
        <Frame user={me.data.user} pathname={pathname} logout={logout}>
          {children}
        </Frame>
      </BusinessProvider>
    </UserCtx.Provider>
  );
}

function Frame({ user, pathname, logout, children }: { user: User; pathname: string; logout: () => Promise<void>; children: ReactNode }) {
  const [collapsed, setCollapsed] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const admin = user.role === "admin";
  const guest = user.role === "guest";
  const [tourOpen, setTourOpen] = useState(false);
  useEffect(() => {
    let off = false;
    try {
      off = localStorage.getItem("civion-tour-skip") === "1"; // для автотестов и тех, кто не хочет тур
    } catch {
      /* без хранилища тур покажем */
    }
    if (!guest && user.tour_done === false && !off) setTourOpen(true);
  }, [guest, user.tour_done]);

  useEffect(() => {
    try {
      setCollapsed(localStorage.getItem("civion-sidebar") === "1");
    } catch {
      /* без хранилища – развёрнутая панель */
    }
  }, []);
  useEffect(() => setMoreOpen(false), [pathname]);

  const toggle = () => {
    setCollapsed((c) => {
      try {
        localStorage.setItem("civion-sidebar", c ? "0" : "1");
      } catch {
        /* ignore */
      }
      return !c;
    });
  };

  const items: NavItem[] = [...NAV];
  const bottom: NavItem[] = [NAV_SETTINGS, ...(admin ? [NAV_ADMIN] : [])];

  return (
    <div className="app-root min-h-screen bg-bg text-ink">
      <a href="#content" className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-50 focus:rounded-lg focus:bg-white focus:px-4 focus:py-2 focus:text-black">
        К содержимому
      </a>

      {/* боковая панель (планшет и десктоп) */}
      <aside
        className={`fixed inset-y-0 left-0 z-30 hidden flex-col border-r border-line bg-surface transition-[width] duration-200 md:flex ${collapsed ? "w-[76px]" : "w-[248px]"}`}
        aria-label="Разделы приложения"
      >
        <div className={`flex h-[68px] items-center ${collapsed ? "justify-center" : "justify-between px-5"}`}>
          {!collapsed && (
            <Link href="/app" className="logo" aria-label="CiVion, Пульс бизнеса">
              <i aria-hidden="true" />
              CiVion
            </Link>
          )}
          <button
            type="button"
            onClick={toggle}
            aria-label={collapsed ? "Развернуть меню" : "Свернуть меню"}
            aria-expanded={!collapsed}
            className="grid h-9 w-9 place-items-center rounded-lg text-ink2 hover:bg-glass"
          >
            <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" aria-hidden="true">
              <path d={collapsed ? "M9 6l6 6-6 6" : "M15 6l-6 6 6 6"} />
            </svg>
          </button>
        </div>
        <nav className="flex-1 overflow-y-auto px-3 pb-3">
          <ul className="grid gap-1">
            {items.map((it) => (
              <NavLink key={it.href} it={it} active={isActive(pathname, it.href)} collapsed={collapsed} />
            ))}
          </ul>
        </nav>
        <ul className="grid gap-1 border-t border-line p-3">
          {bottom.map((it) => (
            <NavLink key={it.href} it={it} active={isActive(pathname, it.href)} collapsed={collapsed} />
          ))}
        </ul>
      </aside>

      <div className={`transition-[padding] duration-200 ${collapsed ? "md:pl-[76px]" : "md:pl-[248px]"}`}>
        <TopBar user={user} logout={logout} />
        {guest && (
          <div role="status" data-testid="guest-banner" className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-glass px-4 py-2 text-[14px] text-ink2 md:px-8">
            <span>Вы смотрите демо: данные придуманы, менять ничего нельзя.</span>
            <Link href="/register" className="underline">Зарегистрироваться и загрузить свои данные</Link>
          </div>
        )}
        <main id="content" tabIndex={-1} className="mx-auto w-full max-w-[1280px] px-4 pb-28 pt-8 outline-none md:px-8 md:pb-16">
          {children}
        </main>
      </div>

      {tourOpen && <Tour onClose={() => setTourOpen(false)} />}

      {/* нижняя навигация (телефон) */}
      <nav className="fixed inset-x-0 bottom-0 z-30 border-t border-line bg-surface pb-[env(safe-area-inset-bottom)] md:hidden" aria-label="Основные разделы">
        <ul className="grid grid-cols-5">
          {[NAV[0], NAV[1], NAV[2], NAV[4]].map((it) => (
            <li key={it.href}>
              <Link
                href={it.href}
                prefetch={false}
                aria-current={isActive(pathname, it.href) ? "page" : undefined}
                className={`flex h-16 flex-col items-center justify-center gap-1 text-[11px] ${isActive(pathname, it.href) ? "text-ink" : "text-ink3"}`}
              >
                <Icon name={it.icon} />
                {it.short ?? it.label}
              </Link>
            </li>
          ))}
          <li>
            <button
              type="button"
              onClick={() => setMoreOpen(true)}
              aria-haspopup="dialog"
              className="flex h-16 w-full flex-col items-center justify-center gap-1 text-[11px] text-ink3"
            >
              <svg viewBox="0 0 24 24" className="h-5 w-5" fill="currentColor" aria-hidden="true">
                <circle cx="5" cy="12" r="1.6" />
                <circle cx="12" cy="12" r="1.6" />
                <circle cx="19" cy="12" r="1.6" />
              </svg>
              Ещё
            </button>
          </li>
        </ul>
      </nav>
      {moreOpen && (
        <div role="dialog" aria-modal="true" aria-label="Все разделы" className="fixed inset-0 z-40 md:hidden">
          <button type="button" aria-label="Закрыть" className="absolute inset-0 bg-black/60" onClick={() => setMoreOpen(false)} />
          <div className="absolute inset-x-0 bottom-0 max-h-[80vh] overflow-y-auto rounded-t-2xl border-t border-line bg-surface p-4 pb-[calc(1rem+env(safe-area-inset-bottom))]">
            <ul className="grid gap-1">
              {[...items, ...bottom].map((it) => (
                <li key={it.href}>
                  <Link
                    href={it.href}
                    prefetch={false}
                    aria-current={isActive(pathname, it.href) ? "page" : undefined}
                    className={`flex items-center gap-3 rounded-lg px-3 py-3 text-[16px] ${isActive(pathname, it.href) ? "bg-glass3 text-ink" : "text-ink2"}`}
                  >
                    <Icon name={it.icon} />
                    {it.label}
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}
    </div>
  );
}

function NavLink({ it, active, collapsed }: { it: NavItem; active: boolean; collapsed: boolean }) {
  return (
    <li>
      <Link
        href={it.href}
        prefetch={false}
        title={collapsed ? it.label : undefined}
        data-tour={`nav-${it.href}`}
        aria-current={active ? "page" : undefined}
        aria-label={collapsed ? it.label : undefined}
        className={`flex h-11 items-center gap-3 rounded-lg text-[15px] transition-colors ${collapsed ? "justify-center" : "px-3"} ${
          active ? "bg-glass3 text-ink" : "text-ink2 hover:bg-glass hover:text-ink"
        }`}
      >
        <Icon name={it.icon} className="h-5 w-5 shrink-0" />
        {!collapsed && <span className="truncate">{it.label}</span>}
      </Link>
    </li>
  );
}

function ThemeToggle() {
  const [theme, setTheme] = useTheme();
  const next = theme === "dark" ? "light" : "dark";
  return (
    <button
      type="button"
      onClick={() => setTheme(next)}
      aria-label={theme === "dark" ? "Включить светлую тему" : "Включить тёмную тему"}
      data-testid="theme-toggle"
      className="grid h-10 w-10 place-items-center rounded-lg text-ink2 hover:bg-glass"
    >
      <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        {theme === "dark" ? (
          <path d="M12 3v2m0 14v2M3 12h2m14 0h2M5.6 5.6l1.4 1.4m10 10l1.4 1.4m0-12.8L17 7M7 17l-1.4 1.4M12 16a4 4 0 100-8 4 4 0 000 8z" />
        ) : (
          <path d="M20 14.5A8 8 0 019.5 4 8 8 0 1020 14.5z" />
        )}
      </svg>
    </button>
  );
}

function TopBar({ user, logout }: { user: User; logout: () => Promise<void> }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onDoc);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDoc);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <header className="sticky top-0 z-20 flex h-[68px] items-center justify-between gap-3 border-b border-line bg-bg/90 px-4 backdrop-blur-xl md:px-8">
      <div className="flex items-center gap-3">
        <Link href="/app" className="logo md:hidden" aria-label="CiVion, Пульс бизнеса">
          <i aria-hidden="true" />
          CiVion
        </Link>
        <BusinessSwitcher />
      </div>
      <div className="flex items-center gap-1">
        <ThemeToggle />
        <Bell />
        <div className="relative" ref={ref}>
          <button
            type="button"
            onClick={() => setOpen((o) => !o)}
            aria-haspopup="menu"
            aria-expanded={open}
            data-testid="user-menu"
            className="flex h-10 items-center gap-2 rounded-lg px-2 text-[14px] text-ink2 hover:bg-glass"
          >
            <span aria-hidden="true" className="grid h-8 w-8 place-items-center rounded-full bg-glass3 text-[13px] uppercase text-ink">
              {user.email.slice(0, 1)}
            </span>
            <span className="hidden max-w-[180px] truncate sm:block">{user.email}</span>
          </button>
          {open && (
            <div role="menu" className="absolute right-0 top-12 w-60 rounded-card border border-line bg-surface p-2 shadow-[var(--shadow)]">
              <div className="truncate px-3 py-2 text-[13px] text-ink3">{user.email}</div>
              <Link role="menuitem" href="/app/settings" prefetch={false} className="block rounded-lg px-3 py-2.5 text-[15px] text-ink2 hover:bg-glass hover:text-ink">
                Настройки
              </Link>
              <button
                type="button"
                role="menuitem"
                onClick={logout}
                data-testid="logout"
                className="block w-full rounded-lg px-3 py-2.5 text-left text-[15px] text-ink2 hover:bg-glass hover:text-ink"
              >
                Выйти
              </button>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
