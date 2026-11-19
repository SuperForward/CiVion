"use client";

import { useMemo, useState } from "react";
import { help, type HelpSection } from "@/lib/stage10";
import { useAsync } from "@/lib/useAsync";
import { Chip, ErrorState, GlassCard, PageHeader, SkeletonText } from "@/components/ui/primitives";
import { Markdown } from "@/components/stage10/Markdown";

const TABS = [
  { id: "guide", label: "Руководство" },
  { id: "methodology", label: "Методология и источники" },
] as const;

export function HelpPage() {
  const q = useAsync((s) => help.get(s), []);
  const [tab, setTab] = useState<"guide" | "methodology">("guide");
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState<string | null>(null);

  const sections: HelpSection[] = useMemo(() => {
    const all = q.data?.[tab] ?? [];
    const s = query.trim().toLowerCase();
    return s ? all.filter((x) => (x.title + " " + x.body).toLowerCase().includes(s)) : all;
  }, [q.data, tab, query]);
  const searching = query.trim().length > 0;

  return (
    <>
      <PageHeader eyebrow="Инструкция" title="Помощь" lead="Как пользоваться CiVion, как читать прогнозы и интервалы, откуда берутся данные. Поиск работает по всему тексту." />
      <div className="mb-5 flex flex-wrap items-center gap-3">
        <div className="flex gap-2" role="tablist" aria-label="Разделы справки">
          {TABS.map((t) => (
            <Chip key={t.id} active={tab === t.id} onClick={() => { setTab(t.id); setOpen(null); }}>{t.label}</Chip>
          ))}
        </div>
        <input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Поиск по справке: например, «интервал» или «выписка»"
          aria-label="Поиск по справке"
          data-testid="help-search"
          className="h-11 min-w-[260px] flex-1 rounded-lg border border-line bg-glass px-3.5 text-[15px] text-ink outline-none placeholder:text-ink3 focus:border-cyan"
        />
      </div>
      {q.loading && !q.data ? (
        <SkeletonText lines={6} />
      ) : q.error ? (
        <ErrorState message={q.error.message} onRetry={q.reload} />
      ) : sections.length === 0 ? (
        <p className="text-ink2" data-testid="help-empty">По запросу «{query}» ничего не найдено. Попробуйте другое слово.</p>
      ) : (
        <div className="grid gap-3" data-testid="help-sections">
          {sections.map((s) => {
            const isOpen = searching || open === s.id || (open === null && s === sections[0] && !searching);
            return (
              <GlassCard as="section" key={s.id}>
                <h2 className="text-[20px]">
                  <button type="button" className="flex w-full items-center justify-between gap-3 text-left" aria-expanded={isOpen} onClick={() => setOpen(isOpen && !searching ? "" : s.id)}>
                    {s.title}
                    <span aria-hidden="true" className="text-ink3">{isOpen ? "−" : "+"}</span>
                  </button>
                </h2>
                {isOpen && <div className="mt-3"><Markdown text={s.body} /></div>}
              </GlassCard>
            );
          })}
        </div>
      )}
    </>
  );
}
