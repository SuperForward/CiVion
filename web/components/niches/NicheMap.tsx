"use client";

import { useMemo, useState } from "react";
import type { MapItem } from "@/lib/niches";

const W = 720;
const H = 440;
const PAD = { l: 52, r: 16, t: 16, b: 46 };

/** Карта ниш: спрос (по оси X) × давление на маржу (по оси Y), размер пузыря – конкуренция. Выбранная ниша и найденные поиском подсвечены. */
export function NicheMap({
  items,
  selected,
  query,
  onSelect,
}: {
  items: MapItem[];
  selected: string | null;
  query: string;
  onSelect: (code: string) => void;
}) {
  const [hover, setHover] = useState<MapItem | null>(null);
  const q = query.trim().toLowerCase();
  const matches = useMemo(
    () => new Set(q ? items.filter((i) => i.label.toLowerCase().includes(q) || i.name.toLowerCase().includes(q) || i.terms.includes(q) || i.okved.startsWith(q)).map((i) => i.okved) : []),
    [items, q],
  );
  const x = (v: number) => PAD.l + (v / 100) * (W - PAD.l - PAD.r);
  const y = (v: number) => H - PAD.b - (v / 100) * (H - PAD.t - PAD.b);
  const r = (c: number) => 3.5 + (c / 100) * 11;
  const sorted = useMemo(() => [...items].sort((a, b) => b.competition - a.competition), [items]); // крупные внизу, мелкие сверху

  return (
    <div className="relative" data-testid="niche-map">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Карта ниш: спрос по горизонтали, давление на маржу по вертикали, размер пузыря – конкуренция" className="h-auto w-full">
        <rect x={x(50)} y={y(100)} width={x(100) - x(50)} height={y(50) - y(100)} fill="var(--loss)" opacity="0.05" />
        <rect x={x(50)} y={y(50)} width={x(100) - x(50)} height={y(0) - y(50)} fill="var(--gain)" opacity="0.07" />
        {[0, 25, 50, 75, 100].map((t) => (
          <g key={t}>
            <line x1={x(t)} x2={x(t)} y1={y(0)} y2={y(100)} stroke="var(--chart-grid)" />
            <line x1={x(0)} x2={x(100)} y1={y(t)} y2={y(t)} stroke="var(--chart-grid)" />
            <text x={x(t)} y={H - PAD.b + 16} textAnchor="middle" fontSize="11" fill="var(--chart-axis)">{t}</text>
            <text x={PAD.l - 8} y={y(t) + 4} textAnchor="end" fontSize="11" fill="var(--chart-axis)">{t}</text>
          </g>
        ))}
        <text x={(PAD.l + W - PAD.r) / 2} y={H - 6} textAnchor="middle" fontSize="12" fill="var(--chart-axis)">Спрос (0–100) →</text>
        <text transform={`translate(14 ${(PAD.t + H - PAD.b) / 2}) rotate(-90)`} textAnchor="middle" fontSize="12" fill="var(--chart-axis)">Давление на маржу (0–100) →</text>
        <text x={x(98)} y={y(98)} textAnchor="end" fontSize="11" fill="var(--loss)" opacity="0.85">спрос растёт, но маржа под давлением</text>
        <text x={x(98)} y={y(3)} textAnchor="end" fontSize="11" fill="var(--gain)" opacity="0.9">спрос растёт, маржа свободна</text>
        {sorted.map((it) => {
          const sel = selected === it.okved;
          const hit = matches.has(it.okved);
          const dim = q && !hit && !sel;
          return (
            <circle
              key={it.okved}
              cx={x(it.demand)}
              cy={y(it.margin_pressure)}
              r={r(it.competition) + (sel ? 2 : 0)}
              fill={sel ? "var(--ink)" : hit ? "var(--warn)" : "var(--cyan)"}
              fillOpacity={dim ? 0.1 : sel ? 0.95 : 0.45}
              stroke={sel ? "var(--ink)" : hit ? "var(--warn)" : "var(--cyan)"}
              strokeOpacity={dim ? 0.15 : 0.9}
              strokeWidth={sel ? 2 : 1}
              data-testid={`map-dot-${it.okved}`}
              tabIndex={0}
              role="button"
              aria-label={`${it.okved} ${it.label}: спрос ${Math.round(it.demand)}, давление на маржу ${Math.round(it.margin_pressure)}, конкуренция ${Math.round(it.competition)}`}
              className="cursor-pointer outline-none focus-visible:stroke-[3px]"
              onMouseEnter={() => setHover(it)}
              onMouseLeave={() => setHover(null)}
              onFocus={() => setHover(it)}
              onBlur={() => setHover(null)}
              onClick={() => onSelect(it.okved)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  onSelect(it.okved);
                }
              }}
            />
          );
        })}
      </svg>
      {hover && (
        <div
          className="pointer-events-none absolute left-3 top-3 max-w-[300px] rounded-lg border border-line bg-surface px-3 py-2 text-[13px] shadow-lg"
          data-testid="map-tooltip"
        >
          <div className="font-medium">{hover.okved} · {hover.label}</div>
          <div className="text-ink2">Спрос {Math.round(hover.demand)} · давление на маржу {Math.round(hover.margin_pressure)} · конкуренция {Math.round(hover.competition)}</div>
          <div className="text-ink3">{hover.count.toLocaleString("ru-RU")} МСП, {hover.per_10k} на 10 тыс. жителей</div>
        </div>
      )}
    </div>
  );
}
