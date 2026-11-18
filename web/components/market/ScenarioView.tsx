"use client";

import { useMemo, useState } from "react";
import { macro, type MacroScenarios, type MacroTarget } from "@/lib/api";
import { fmtDate, fmtNum, fmtPeriod } from "@/lib/format";
import { SCEN_ORDER, SCEN_TEXT } from "@/lib/market";
import { useAsync } from "@/lib/useAsync";
import { Chart, type Palette } from "@/components/ui/Chart";
import { Chip, ErrorState, GlassCard, Skeleton, StatTile } from "@/components/ui/primitives";

const HORIZONS = [1, 3, 6, 12] as const;

export function ScenarioView({ target }: { target: MacroTarget }) {
  const q = useAsync((s) => macro.scenarios(target.id, s), [target.id]);
  const [h, setH] = useState<number>(12);

  if (q.loading && !q.data)
    return (
      <div className="grid gap-4" role="status" aria-label="Загрузка сценариев">
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-[380px] w-full" />
      </div>
    );
  if (q.error || !q.data) return <ErrorState message={q.error?.message} onRetry={q.reload} />;
  return (
    <div className="grid gap-6">
      <div className="grid gap-1.5">
        <span className="text-[13px] text-ink3" id="hz-l">
          Горизонт
        </span>
        <div className="flex gap-1.5" role="group" aria-labelledby="hz-l">
          {HORIZONS.map((x) => (
            <Chip key={x} active={h === x} onClick={() => setH(x)}>
              {x} мес.
            </Chip>
          ))}
        </div>
      </div>
      <Body s={q.data} h={h} />
    </div>
  );
}

function Body({ s, h }: { s: MacroScenarios; h: number }) {
  const names = SCEN_ORDER.filter((n) => s.scenarios[n]).concat(Object.keys(s.scenarios).filter((n) => !SCEN_ORDER.includes(n)));
  const cut = (n: string) => s.scenarios[n].points.slice(0, h);

  const build = useMemo(
    () => (p: Palette) => {
      const colors: Record<string, string> = { низкий: p.steel, базовый: p.hist, высокий: p.fc };
      const dashes: Record<string, string> = { низкий: "dotted", базовый: "solid", высокий: "dashed" };
      const base = cut(names[0]);
      const labels = [s.last_date ?? "", ...base.map((x) => x.period)];
      return {
        animation: false,
        grid: { left: 8, right: 16, top: 24, bottom: 8, containLabel: true },
        tooltip: {
          trigger: "axis",
          confine: true,
          backgroundColor: p.surface,
          borderColor: p.grid,
          textStyle: { color: p.ink, fontFamily: "inherit" },
          formatter: (raw: unknown) => {
            const arr = raw as { dataIndex: number; seriesName: string; value: number | null; color: string }[];
            const i = arr[0]?.dataIndex ?? 0;
            const rows = arr.map((a) => `<div style="display:flex;justify-content:space-between;gap:16px"><span style="color:${a.color}">${a.seriesName}</span><b>${fmtNum(a.value, 2)}</b></div>`).join("");
            return `<div style="min-width:160px"><div style="margin-bottom:4px;color:${p.axis}">${i === 0 ? "Сейчас" : fmtPeriod(labels[i])}</div>${rows}</div>`;
          },
        },
        xAxis: {
          type: "category",
          data: labels,
          boundaryGap: false,
          axisLine: { lineStyle: { color: p.grid } },
          axisTick: { show: false },
          axisLabel: { color: p.axis, hideOverlap: true, formatter: (v: string, i: number) => (i === 0 ? "сейчас" : fmtPeriod(v)) },
        },
        yAxis: {
          type: "value",
          scale: true,
          name: s.unit,
          nameTextStyle: { color: p.axis, align: "left" },
          axisLabel: { color: p.axis, formatter: (v: number) => fmtNum(v, 2) },
          splitLine: { lineStyle: { color: p.grid } },
        },
        series: names.map((n) => ({
          name: n[0].toUpperCase() + n.slice(1),
          type: "line",
          data: [s.last_value, ...cut(n).map((x) => x.value)],
          symbol: "circle",
          symbolSize: 5,
          lineStyle: { color: colors[n] ?? p.axis, width: 2, type: dashes[n] ?? "solid" },
          itemStyle: { color: colors[n] ?? p.axis },
        })),
      };
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [s, h],
  );

  const end = (n: string) => cut(n).at(-1);
  return (
    <>
      <div
        role="note"
        className="rounded-card border border-line bg-[color-mix(in_srgb,var(--warn)_12%,transparent)] px-5 py-4 text-[15px] leading-snug text-ink"
      >
        <b className="font-medium">Это сценарии, а не прогноз.</b> {s.label.replace(/^Сценарии, а не прогноз: /, "Они ")}
      </div>

      <div className="grid gap-4 sm:grid-cols-4">
        <StatTile label={`Сейчас, ${fmtDate(s.last_date)}`} value={fmtNum(s.last_value, 2)} hint={s.unit} />
        {names.map((n) => (
          <StatTile key={n} label={`${n[0].toUpperCase() + n.slice(1)}, через ${h} мес.`} value={fmtNum(end(n)?.value, 2)} hint={fmtPeriod(end(n)?.period)} />
        ))}
      </div>

      <GlassCard as="section">
        <h2 className="mb-3 text-[20px]">Три сценария на {h} мес.</h2>
        <div data-testid="forecast-chart">
          <Chart build={build} deps={[build]} label={`График: сценарии, ${s.name}`} height={380} />
        </div>
      </GlassCard>

      <section aria-labelledby="sc-h">
        <h2 id="sc-h" className="mb-3 text-[20px]">
          Что значит каждый сценарий
        </h2>
        <div className="grid gap-4 md:grid-cols-3">
          {names.map((n) => (
            <GlassCard key={n} as="article">
              <h3 className="mb-2 text-[18px]">{n[0].toUpperCase() + n.slice(1)}</h3>
              <p className="mb-3 text-[15px] leading-snug text-ink2">{SCEN_TEXT[n] ?? ""}</p>
              <p className="text-[13px] leading-snug text-ink3">Как посчитан: {s.scenarios[n].method}.</p>
            </GlassCard>
          ))}
        </div>
      </section>

      <footer className="grid gap-1.5 text-[13px] leading-relaxed text-ink3">
        <p>
          Источник: {s.source}. Последнее значение на {fmtDate(s.last_date)}. Сценарии не учитывают решения регуляторов и внешние шоки, поэтому их не стоит читать как «наиболее вероятное значение».
        </p>
        <p>Версия расчёта: {s.run_id}.</p>
      </footer>
    </>
  );
}
