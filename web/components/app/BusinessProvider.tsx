"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { biz, type Business } from "@/lib/business";
import { useAsync } from "@/lib/useAsync";

type Ctx = {
  loading: boolean;
  error: Error | null;
  businesses: Business[];
  current: Business | null;
  isDemo: boolean;
  select: (id: number) => void;
  openDemo: () => Promise<Business>;
  refresh: () => void;
  /** Подставить свежие данные бизнеса (после сохранения анкеты), не дожидаясь перезапроса списка. */
  upsert: (b: Business) => void;
};

const BizCtx = createContext<Ctx | null>(null);
const KEY = "civion-business";

export function useBusiness(): Ctx {
  const v = useContext(BizCtx);
  if (!v) throw new Error("useBusiness вне BusinessProvider");
  return v;
}

function readStored(): number | null {
  try {
    const v = localStorage.getItem(KEY);
    return v ? Number(v) || null : null;
  } catch {
    return null;
  }
}

/** Текущий бизнес для всех разделов: свой из списка или демо (его открывает любой пользователь, только чтение). */
export function BusinessProvider({ children }: { children: ReactNode }) {
  const list = useAsync((s) => biz.list(s), []);
  const [selected, setSelected] = useState<number | null>(null);
  const [demo, setDemo] = useState<Business | null>(null);
  const [overrides, setOverrides] = useState<Record<number, Business>>({});

  useEffect(() => {
    setSelected(readStored());
  }, []);

  const own = useMemo(() => (list.data?.items ?? []).map((b) => overrides[b.id] ?? b), [list.data, overrides]);

  // сохранённый выбор указывает не на свой бизнес – возможно, это демо: подгружаем его (читать может любой)
  useEffect(() => {
    if (!list.data || selected === null || demo?.id === selected) return;
    if (own.some((b) => b.id === selected)) return;
    biz.get(selected).then(
      (b) => (b.is_demo ? setDemo(b) : setSelected(null)),
      () => setSelected(null),
    );
  }, [list.data, selected, own, demo]);

  const select = useCallback((id: number) => {
    setSelected(id);
    try {
      localStorage.setItem(KEY, String(id));
    } catch {
      /* без хранилища – выбор живёт до перезагрузки */
    }
  }, []);

  const openDemo = useCallback(async () => {
    const d = await biz.openDemo();
    setDemo(d);
    select(d.id);
    return d;
  }, [select]);

  const upsert = useCallback((b: Business) => {
    setOverrides((o) => ({ ...o, [b.id]: b }));
    if (b.is_demo) setDemo(b);
  }, []);

  const current = useMemo(() => {
    if (selected !== null) {
      const f = own.find((b) => b.id === selected) ?? (demo && demo.id === selected ? demo : null);
      if (f) return f;
    }
    return own[0] ?? null;
  }, [selected, own, demo]);

  const value: Ctx = {
    loading: list.loading && !list.data,
    error: list.error,
    businesses: own,
    current,
    isDemo: !!current?.is_demo,
    select,
    openDemo,
    refresh: list.reload,
    upsert,
  };
  return <BizCtx.Provider value={value}>{children}</BizCtx.Provider>;
}
