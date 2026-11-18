"use client";

import { useEffect, useState } from "react";
import { events, fmtAgo, SIGN_LABEL, sourceName, type EventCard, type EventFeed } from "@/lib/events";
import { useAsync } from "@/lib/useAsync";
import { useBusiness } from "@/components/app/BusinessProvider";
import { Button } from "@/components/ui/Button";
import { Chip, EmptyState, ErrorState, GlassCard, PageHeader, Skeleton } from "@/components/ui/primitives";

const PAGE = 15;

function signTone(sign: number): "gain" | "loss" | "neutral" {
  return sign > 0 ? "gain" : sign < 0 ? "loss" : "neutral";
}

/** Сила события 1–3 точками: заполненные – сила. */
function Strength({ n }: { n: number }) {
  return (
    <span className="inline-flex items-center gap-1" role="img" aria-label={`сила ${n} из 3`} title={`сила события ${n} из 3`}>
      {[1, 2, 3].map((i) => (
        <i key={i} className={`block h-1.5 w-3 rounded-full ${i <= n ? "bg-ink" : "bg-glass3"}`} />
      ))}
    </span>
  );
}

export function EventCardView({ e, compact = false }: { e: EventCard; compact?: boolean }) {
  const extra = e.sources.slice(1);
  return (
    <article className="grid gap-3 rounded-card border border-line bg-glass p-5" data-testid="event-card" data-kind={e.kind} aria-label={e.title}>
      <div className="flex flex-wrap items-center gap-2">
        <Chip>{e.kind_name}</Chip>
        <Chip tone={signTone(e.sign)} title="типичное влияние на малый бизнес">
          {e.sign > 0 ? "▲" : e.sign < 0 ? "▼" : "●"} {SIGN_LABEL[e.sign]}
        </Chip>
        <Strength n={e.strength} />
        {e.regions.length > 0 && <Chip title="регион события">{e.regions.map((r) => r.name).join(", ")}</Chip>}
        <time className="ml-auto text-[13px] text-ink3" dateTime={e.published_at}>
          {fmtAgo(e.published_at)}
        </time>
      </div>
      <h3 className="text-[18px] font-normal leading-snug tracking-[-0.01em]">
        <a href={e.url} target="_blank" rel="noopener noreferrer" className="hover:underline">
          {e.title}
        </a>
      </h3>
      {e.impact && (
        <div className="rounded-[10px] border border-line bg-surface2 p-3" data-testid="event-impact">
          <div className="mb-1 text-[13px] font-medium text-ink3">Что это значит для вас</div>
          <p className={`text-[15px] leading-relaxed ${e.impact.quantified && (e.impact.amount_rub ?? 0) < 0 ? "text-ink" : "text-ink2"}`}>{e.impact.text}</p>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-ink3">
        <span>
          Источник:{" "}
          <a href={e.url} target="_blank" rel="noopener noreferrer" className="text-ink2 underline-offset-2 hover:underline">
            {sourceName(e.source)}
          </a>
        </span>
        {!compact && extra.length > 0 && (
          <span data-testid="also-in">
            также:{" "}
            {extra.map((s, i) => (
              <span key={s.url}>
                {i > 0 && ", "}
                <a href={s.url} target="_blank" rel="noopener noreferrer" className="text-ink2 underline-offset-2 hover:underline">
                  {sourceName(s.source)}
                </a>
              </span>
            ))}
          </span>
        )}
        {e.relevance !== undefined && !compact && <span title="значимость для вашего бизнеса">значимость {Math.round(e.relevance * 100)}%</span>}
      </div>
    </article>
  );
}

export function EventsPage() {
  const { current, loading } = useBusiness();
  const id = current?.id;
  const [kind, setKind] = useState<string>("");
  const [region, setRegion] = useState<string>("");
  const [qInput, setQInput] = useState("");
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<"time" | "relevance">("time");
  const [pages, setPages] = useState<EventFeed[]>([]);
  const [cursor, setCursor] = useState<string | undefined>(undefined);
  const [more, setMore] = useState(false);

  useEffect(() => {
    const t = setTimeout(() => setQ(qInput.trim()), 300);
    return () => clearTimeout(t);
  }, [qInput]);

  // любое изменение фильтра – с первой страницы
  useEffect(() => {
    setPages([]);
    setCursor(undefined);
  }, [id, kind, region, q, sort]);

  const feed = useAsync(
    (s) => (loading ? Promise.resolve(null) : events.feed(id, { kind, region, q, sort, cursor, limit: PAGE }, s)),
    [id, loading, kind, region, q, sort, cursor],
  );
  useEffect(() => {
    if (feed.data) {
      setPages((p) => (cursor ? [...p.filter((x) => x.next_cursor !== feed.data!.next_cursor), feed.data!] : [feed.data!]));
      setMore(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [feed.data]);

  if (loading) return <Skeleton className="h-64 w-full" />;
  const items = pages.flatMap((p) => p.items);
  const first = pages[0] ?? feed.data;
  const last = pages[pages.length - 1];
  const facets = first?.facets;

  return (
    <>
      <PageHeader
        eyebrow={current ? current.name : "Новости и события"}
        title="События"
        lead={
          current
            ? "Новости, законы и решения, которые касаются вашего региона, отрасли и затрат, – с оценкой, что это значит для вас в рублях."
            : "Лента классифицированных новостей и законов. Выберите бизнес, чтобы увидеть, что из этого касается вас."
        }
      />
      <div className="mb-6 grid gap-3" data-testid="events-filters">
        <div className="flex flex-wrap items-center gap-2">
          <label className="sr-only" htmlFor="ev-search">Поиск по заголовкам</label>
          <input
            id="ev-search"
            type="search"
            value={qInput}
            onChange={(e) => setQInput(e.target.value)}
            placeholder="Поиск по заголовкам"
            className="h-10 min-w-[240px] flex-1 rounded-[10px] border border-line bg-surface2 px-3 text-[15px] text-ink placeholder:text-ink3 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan"
          />
          <label className="sr-only" htmlFor="ev-region">Регион</label>
          <select
            id="ev-region"
            value={region}
            onChange={(e) => setRegion(e.target.value)}
            className="h-10 rounded-[10px] border border-line bg-surface2 px-3 text-[15px] text-ink focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan"
          >
            <option value="">Все регионы</option>
            {(facets?.regions ?? []).map((r) => (
              <option key={r.code} value={r.code}>
                {r.name} ({r.n})
              </option>
            ))}
          </select>
          {current && (
            <div className="flex gap-1" role="group" aria-label="Порядок">
              <Chip active={sort === "time"} onClick={() => setSort("time")}>по времени</Chip>
              <Chip active={sort === "relevance"} onClick={() => setSort("relevance")}>по значимости</Chip>
            </div>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Вид события">
          <Chip active={kind === ""} onClick={() => setKind("")}>Все</Chip>
          {(facets?.kinds ?? []).map((k) => (
            <Chip key={k.id} active={kind === k.id} onClick={() => setKind(k.id)} title={`${k.n} событий`}>
              {k.name} · {k.n}
            </Chip>
          ))}
        </div>
      </div>

      {feed.loading && items.length === 0 ? (
        <div className="grid gap-4"><Skeleton className="h-40 w-full" /><Skeleton className="h-40 w-full" /><Skeleton className="h-40 w-full" /></div>
      ) : feed.error && items.length === 0 ? (
        <ErrorState message={feed.error.message} onRetry={feed.reload} />
      ) : items.length === 0 ? (
        <EmptyState title="Событий не найдено">
          {kind || region || q ? "Под выбранные фильтры ничего не подошло: сбросьте фильтры или измените запрос." : "За последние дни нет значимых для вас событий. Лента обновляется каждый час."}
          {(kind || region || q) && (
            <div className="mt-4">
              <Button variant="ghost" size="sm" onClick={() => { setKind(""); setRegion(""); setQInput(""); }}>Сбросить фильтры</Button>
            </div>
          )}
        </EmptyState>
      ) : (
        <div className="grid gap-4" data-testid="events-list">
          <p className="text-[13px] text-ink3" data-testid="events-total">
            Найдено: {first?.total ?? items.length}. {current ? "Показаны события, значимые для вашего бизнеса, за последние " : "Показаны события за последние "}
            {first?.window_days ?? 14} дн.
          </p>
          {items.map((e) => (
            <EventCardView key={e.id} e={e} />
          ))}
          {last?.next_cursor && (
            <div className="flex justify-center">
              <Button
                variant="ghost"
                size="sm"
                disabled={more || feed.loading}
                onClick={() => {
                  setMore(true);
                  setCursor(last.next_cursor ?? undefined);
                }}
              >
                Показать ещё
              </Button>
            </div>
          )}
        </div>
      )}
      <GlassCard className="mt-8 text-[13px] text-ink3">
        Мы храним только заголовки, ссылки и метаданные новостей – тексты статей остаются у изданий. Оценка в рублях – порядок величины
        по вашей чувствительности к факторам, а не прогноз.
      </GlassCard>
    </>
  );
}
