"use client";

import { useEffect, useMemo, useState } from "react";
import { biz, type City } from "@/lib/business";
import { niches, type MapItem, type NicheCard } from "@/lib/niches";
import { useAsync } from "@/lib/useAsync";
import { useBusiness } from "@/components/app/BusinessProvider";
import { Button } from "@/components/ui/Button";
import { Chip, EmptyState, ErrorState, GlassCard, PageHeader, Skeleton } from "@/components/ui/primitives";
import { Gauge } from "./Gauge";
import { NicheMap } from "./NicheMap";
import { SeasonSources, SeasonStrip } from "./SeasonStrip";

const PHASE: Record<string, string> = { rising: "Сезон набирает силу", peak: "Пик сезона", falling: "Спад", trough: "Сезонный провал", flat: "Без выраженной сезонности" };
const GOOD_HIGH: Record<string, boolean | undefined> = { demand: true, margin_pressure: false, competition: false, pricing_window: true, season_phase: undefined };
const COST_NAMES: Record<string, string> = { purchase: "закупка", logistics: "логистика", rent: "аренда", payroll: "ФОТ", energy: "энергия", other: "прочее" };
const CPI_NAMES: Record<string, string> = { food: "продовольственные товары", nonfood: "непродовольственные товары", services: "услуги" };

export function NichesPage() {
  const { current, loading } = useBusiness();
  const cities = useAsync((s) => biz.cities(s), []);
  const [city, setCity] = useState<string>("");
  const [code, setCode] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [init, setInit] = useState(false);

  // город и ниша по умолчанию – из бизнеса; иначе Москва и ниша выбирается на карте
  useEffect(() => {
    if (init || loading) return;
    setInit(true);
    setCity(current?.city_id || "moscow");
    setCode(current?.okved_main || null);
  }, [init, loading, current]);

  const map = useAsync((s) => (city ? niches.map(city, s) : Promise.resolve(null)), [city]);
  const card = useAsync((s) => (city && code ? niches.card(code, city, current?.id ?? null, s) : Promise.resolve(null)), [city, code, current?.id]);

  const found = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q || !map.data) return [];
    return map.data.items.filter((i) => i.label.toLowerCase().includes(q) || i.name.toLowerCase().includes(q) || i.terms.includes(q) || i.okved.startsWith(q)).slice(0, 8);
  }, [query, map.data]);

  const select = (c: string) => {
    setCode(c);
    if (typeof window !== "undefined") document.getElementById("niche-card")?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  if (loading || !init) return <Skeleton className="h-64 w-full" />;

  return (
    <>
      <PageHeader
        eyebrow="Возможности"
        title="Ниши"
        lead="Карточка вашей ниши: спрос, давление на маржу, конкуренция, сезонный календарь, смежные направления и карта всех ниш города."
        actions={
          <div className="flex items-center gap-2">
            <label htmlFor="niche-city" className="text-[14px] text-ink2">Город</label>
            <select
              id="niche-city"
              value={city}
              onChange={(e) => setCity(e.target.value)}
              data-testid="niche-city"
              className="h-10 rounded-lg border border-line bg-surface px-3 text-[15px] text-ink outline-none focus:border-cyan"
            >
              {(cities.data?.items ?? [{ code: "moscow", name: "Москва", region: "45" } as City]).map((c) => (
                <option key={c.code} value={c.code}>{c.name}</option>
              ))}
            </select>
          </div>
        }
      />

      <div className="grid gap-6">
        <div id="niche-card" className="scroll-mt-24">
          {!code ? (
            <EmptyState
              title="Выберите нишу"
              action={
                <Button href="/app/onboarding" variant="solid" size="sm">
                  Подобрать вид деятельности в анкете
                </Button>
              }
            >
              В анкете бизнеса CiVion подберёт код ОКВЭД по вашему описанию, и здесь появится карточка вашей ниши. Пока можно выбрать любую нишу на карте ниже или найти её по названию.
            </EmptyState>
          ) : card.loading && !card.data ? (
            <Skeleton className="h-96 w-full" />
          ) : card.error ? (
            <ErrorState message={card.error.message} onRetry={card.reload} />
          ) : card.data ? (
            <CardView c={card.data} onSelect={select} ownOkved={current?.okved_main ?? null} />
          ) : null}
        </div>

        <GlassCard as="section">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-[20px]">Карта ниш: {map.data?.city_name ?? ""}</h2>
              <p className="text-[13px] text-ink3">Спрос × давление на маржу, размер пузыря – конкуренция. Нажмите на пузырь, чтобы открыть карточку.</p>
            </div>
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Найти нишу: кофейня, 47.76…"
              aria-label="Поиск ниши"
              data-testid="niche-search"
              className="h-10 w-full max-w-xs rounded-lg border border-line bg-glass px-3 text-[15px] text-ink outline-none placeholder:text-ink3 focus:border-cyan"
            />
          </div>
          {found.length > 0 && (
            <ul className="mb-3 flex flex-wrap gap-2" data-testid="niche-search-results">
              {found.map((i: MapItem) => (
                <li key={i.okved}>
                  <Chip onClick={() => select(i.okved)} active={code === i.okved}>{i.okved} · {i.label}</Chip>
                </li>
              ))}
            </ul>
          )}
          {map.loading && !map.data ? (
            <Skeleton className="h-[420px] w-full" />
          ) : map.error ? (
            <ErrorState message={map.error.message} onRetry={map.reload} />
          ) : map.data?.empty ? (
            <p className="rounded-lg bg-glass2 px-4 py-6 text-ink2">{map.data.hint ?? "Данных по нишам пока нет."}</p>
          ) : (
            <NicheMap items={map.data?.items ?? []} selected={code} query={query} onSelect={select} />
          )}
          <p className="mt-3 text-[12px] text-ink3">
            Индексы – ориентир, а не оценка бизнеса: спрос – сезонная фаза и поисковый интерес, давление на маржу – прогноз ИПЦ затрат и цен продажи, конкуренция – плотность МСП ФНС на 10 тыс. жителей региона среди 13 стартовых регионов.
          </p>
        </GlassCard>
      </div>
    </>
  );
}

function CardView({ c, onSelect, ownOkved }: { c: NicheCard; onSelect: (code: string) => void; ownOkved: string | null }) {
  const phase = c.indices.find((i) => i.id === "season_phase")?.phase;
  return (
    <div className="grid gap-4" data-testid="niche-card-view">
      <GlassCard as="section">
        <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
          <div className="grid gap-1">
            <div className="flex flex-wrap items-center gap-2 text-[13px] text-ink3">
              <span data-testid="card-okved">ОКВЭД {c.okved}</span>
              <span>·</span>
              <span>раздел {c.section}: {c.section_name}</span>
              {ownOkved && ownOkved.startsWith(c.okved) && <Chip tone="gain">ваша ниша</Chip>}
            </div>
            <h2 className="text-[24px] leading-tight tracking-[-0.02em]" data-testid="card-title">{c.label}</h2>
            <p className="max-w-3xl text-[14px] text-ink2">{c.name}. Город: {c.city_name}.</p>
          </div>
        </div>
        {!c.computed ? (
          <p className="rounded-lg bg-glass2 px-4 py-4 text-ink2">{c.hint}</p>
        ) : (
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5" data-testid="gauges">
            {c.indices.map((i) => (
              <Gauge
                key={i.id}
                id={i.id}
                name={i.name}
                value={i.value}
                explanation={i.explanation}
                goodHigh={GOOD_HIGH[i.id]}
                caption={i.id === "season_phase" && i.phase ? PHASE[i.phase] : undefined}
              />
            ))}
          </div>
        )}
        {c.pricing_window_personal && (
          <p className="mt-3 text-[14px] text-ink2" data-testid="pricing-personal">
            Окно ценового манёвра для вашего бизнеса: <b className="font-medium text-ink">{Math.round(c.pricing_window_personal.value)}</b> – {c.pricing_window_personal.explanation}.
          </p>
        )}
      </GlassCard>

      <div className="grid gap-4 lg:grid-cols-[1.5fr_1fr]">
        <GlassCard as="section">
          <h2 className="mb-1 text-[20px]">Сезонный календарь</h2>
          <p className="mb-4 text-[13px] text-ink3">
            Множитель выручки по месяцам (1,00 – обычный месяц){phase && phase !== "flat" ? `. Сейчас: ${PHASE[phase].toLowerCase()}` : ""}.
          </p>
          <SeasonStrip s={c.seasonality} currentMonth={c.current_month} />
          <div className="mt-4 border-t border-line/60 pt-3">
            <SeasonSources s={c.seasonality} />
          </div>
        </GlassCard>

        <GlassCard as="section">
          <h2 className="mb-1 text-[20px]">Смежные ниши</h2>
          <p className="mb-3 text-[13px] text-ink3">Что совмещают компании этой ниши, кому продают и когда у них сезон.</p>
          {c.adjacent.length === 0 ? (
            <p className="text-ink2">Для этой ниши в реестре МСП мало данных, смежные направления не найдены.</p>
          ) : (
            <ol className="grid gap-3" data-testid="adjacent-list">
              {c.adjacent.map((a, i) => (
                <li key={a.okved} className="grid gap-0.5 border-b border-line/60 pb-3 last:border-0 last:pb-0" data-testid={`adjacent-${i}`}>
                  <button type="button" onClick={() => onSelect(a.okved)} className="text-left text-[16px] text-ink underline-offset-4 hover:underline">
                    {i + 1}. {a.name} <span className="text-[13px] text-ink3">({a.okved})</span>
                  </button>
                  <span className="text-[13px] leading-snug text-ink2">{a.reason}</span>
                </li>
              ))}
            </ol>
          )}
        </GlassCard>
      </div>

      <GlassCard as="section">
        <h2 className="mb-3 text-[20px]">Конкуренция и источники</h2>
        <div className="grid gap-4 text-[14px] leading-relaxed text-ink2 md:grid-cols-2">
          <div data-testid="competition-block">
            {c.competition ? (
              <>
                <p>
                  В регионе города <b className="font-medium text-ink">{c.competition.count.toLocaleString("ru-RU")}</b> субъектов МСП с основным видом {c.okved} –{" "}
                  <b className="font-medium text-ink">{c.competition.per_10k.toLocaleString("ru-RU")}</b> на 10 тыс. жителей; плотнее, чем в {Math.round(c.competition.percentile)}% из {c.competition.regions_compared} регионов стартовых городов.
                </p>
                <p>
                  За последние 12 месяцев вошло в реестр {c.competition.new_last_12m.toLocaleString("ru-RU")}.{" "}
                  {c.competition.yoy !== null
                    ? `Число компаний за год изменилось на ${c.competition.yoy >= 0 ? "+" : "−"}${Math.round(Math.abs(c.competition.yoy) * 100)}% (срезы ${c.competition.prev_snapshot} и ${c.competition.snapshot}).`
                    : "Изменение за год появится при втором срезе реестра."}
                </p>
              </>
            ) : (
              <p>Данных реестра МСП по этой нише в регионе нет.</p>
            )}
          </div>
          <div data-testid="links-block">
            {c.links ? (
              <>
                <p>
                  Категория расходов СберИндекса: <b className="font-medium text-ink">{c.links.sber_category_name}</b>. Цены продажи следуют ИПЦ: {c.links.cpi_output.map((x) => CPI_NAMES[x] ?? x).join(", ")}; цены закупки – {c.links.cpi_input.map((x) => CPI_NAMES[x] ?? x).join(", ")}.
                </p>
                <p>
                  Типовая структура затрат: {Object.entries(c.links.costs).filter(([, v]) => v > 0).map(([k, v]) => `${COST_NAMES[k] ?? k} ${Math.round(v * 100)}%`).join(", ")}; импортоёмкость {Math.round(c.links.import_intensity * 100)}%. {c.links.justification}.
                </p>
              </>
            ) : (
              <p>Связка ниши с категориями расходов и ИПЦ не заполнена.</p>
            )}
          </div>
        </div>
        <p className="mt-3 text-[12px] text-ink3">
          Источники: единый реестр субъектов МСП ФНС (открытые данные), прогнозы ИПЦ и курсов CiVion (этап 3), поисковый интерес Google Trends, календарные приоры эксперта, погода Open-Meteo, справочник связей reference/okved_links.csv.
        </p>
      </GlassCard>
    </div>
  );
}
