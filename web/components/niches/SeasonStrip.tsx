"use client";

import { CONFIDENCE, MONTHS_SHORT, monthList, type Seasonality } from "@/lib/niches";

/** Цвет ячейки: коэффициент 0,6–1,6 -> прозрачность акцента (выше среднего – циан, ниже – приглушённо). */
function cellStyle(f: number): React.CSSProperties {
  const hi = f >= 1;
  const k = Math.min(1, Math.abs(f - 1) / 0.5);
  const color = hi ? "var(--cyan)" : "var(--steel)";
  return { background: `color-mix(in srgb, ${color} ${Math.round(14 + k * 70)}%, transparent)` };
}

/** Тепловая полоса из 12 месяцев с пиками, провалами, праздниками и текущим месяцем. */
export function SeasonStrip({ s, currentMonth, testId = "season-strip" }: { s: Seasonality; currentMonth?: number; testId?: string }) {
  const events = s.events ?? [];
  const evByMonth = (m: number) => events.filter((e) => e.months.includes(m) && e.uplift > 0).sort((a, b) => b.uplift - a.uplift);
  return (
    <div data-testid={testId}>
      <div className="grid grid-cols-6 gap-1.5 sm:grid-cols-12" role="list" aria-label="Сезонные коэффициенты по месяцам">
        {s.factors.map((f, i) => {
          const m = i + 1;
          const peak = s.peak_months.includes(m);
          const trough = s.trough_months.includes(m);
          const ev = evByMonth(m);
          return (
            <div
              key={m}
              role="listitem"
              data-testid={`season-m${m}`}
              title={`${MONTHS_SHORT[i]}: ×${f.toFixed(2)}${ev.length ? ` · ${ev.map((e) => e.name).join(", ")}` : ""}`}
              className={`grid content-between gap-1 rounded-lg border px-1.5 py-2 text-center ${currentMonth === m ? "border-ink" : "border-line"}`}
              style={cellStyle(f)}
            >
              <div className="text-[12px] uppercase tracking-wide text-ink2">{MONTHS_SHORT[i]}</div>
              <div className="text-[17px] tabular-nums">{f.toFixed(2)}</div>
              <div className="min-h-[14px] text-[11px] leading-tight text-ink2">{peak ? "пик" : trough ? "провал" : ""}</div>
            </div>
          );
        })}
      </div>
      <div className="mt-3 grid gap-1 text-[14px] text-ink2">
        <div>
          <b className="font-medium text-ink">Пики:</b> {monthList(s.peak_months)}. <b className="font-medium text-ink">Провалы:</b> {monthList(s.trough_months)}.
        </div>
        {events.length > 0 && (
          <div data-testid="season-events">
            <b className="font-medium text-ink">Праздники и события (экспертный приор):</b>{" "}
            {events.map((e) => `${e.name} ${e.uplift > 0 ? "+" : "−"}${Math.round(Math.abs(e.uplift) * 100)}%`).join(", ")}.
          </div>
        )}
      </div>
    </div>
  );
}

/** На чём основан профиль: источники с весами и уровень уверенности. */
export function SeasonSources({ s }: { s: Seasonality }) {
  return (
    <div className="grid gap-1.5 text-[13px] leading-relaxed text-ink2" data-testid="season-sources">
      <div>
        Уверенность: <b className="font-medium text-ink">{CONFIDENCE[s.confidence]}</b>
        {s.flat && " – профиль плоский, сезонные данные по нише не найдены."}
      </div>
      {s.sources.length > 0 && (
        <ul className="grid gap-1">
          {s.sources.map((x) => (
            <li key={x.kind}>
              • <b className="font-medium text-ink">{x.label}</b> – вес {Math.round(x.weight * 100)}%. {x.detail}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
