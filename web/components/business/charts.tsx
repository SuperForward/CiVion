"use client";

import { useMemo } from "react";
import { fmtPeriod } from "@/lib/format";
import { fmtRub } from "@/lib/business";
import { Chart, type Palette } from "@/components/ui/Chart";

export type FanPoint = { period: string; p10: number; p50: number; p90: number };
export type HistPoint = { period: string; value: number | null };

function axisMoney(v: number): string {
  const a = Math.abs(v);
  if (a >= 1e6) return `${(v / 1e6).toLocaleString("ru-RU", { maximumFractionDigits: 1 })} млн`;
  if (a >= 1e3) return `${(v / 1e3).toLocaleString("ru-RU", { maximumFractionDigits: 0 })} тыс`;
  return String(Math.round(v));
}

/** История (линия) + прогноз P50 (пунктир) + коридор P10–P90 (заливка); для денежного потока – только веер и нулевая линия. */
export function FanChart({
  history = [],
  forecast,
  height = 320,
  label,
  zeroLine = false,
  forecastName = "Прогноз (P50)",
  testId,
}: {
  history?: HistPoint[];
  forecast: FanPoint[];
  height?: number;
  label: string;
  zeroLine?: boolean;
  forecastName?: string;
  testId?: string;
}) {
  const build = useMemo(
    () => (p: Palette) => {
      const hist = history.filter((x) => x.value !== null);
      const labels = [...hist.map((x) => x.period), ...forecast.map((x) => x.period)];
      const nh = hist.length;
      const last = nh - 1;
      const pad = (arr: (number | null)[]) => [...arr, ...Array(Math.max(0, labels.length - arr.length)).fill(null)] as (number | null)[];
      const histData = pad(hist.map((x) => x.value));
      const at = (key: "p10" | "p50" | "p90") =>
        labels.map((_, i) => (i >= nh ? forecast[i - nh][key] : i === last && nh > 0 ? (hist[last].value as number) : null));
      const p10 = at("p10");
      const p50 = at("p50");
      const p90 = at("p90");
      const spread = p90.map((v, i) => (v === null || p10[i] === null ? null : v - (p10[i] as number)));
      return {
        animation: false,
        grid: { left: 8, right: 16, top: 20, bottom: 8, containLabel: true },
        tooltip: {
          trigger: "axis",
          confine: true,
          backgroundColor: p.surface,
          borderColor: p.grid,
          textStyle: { color: p.ink, fontFamily: "inherit" },
          formatter: (raw: unknown) => {
            const i = (raw as { dataIndex: number }[])[0]?.dataIndex ?? 0;
            const row = (name: string, v: number | null, c: string) =>
              v === null ? "" : `<div style="display:flex;justify-content:space-between;gap:16px"><span style="color:${c}">${name}</span><b>${fmtRub(v)}</b></div>`;
            const isFc = i >= nh;
            return `<div style="min-width:190px"><div style="margin-bottom:4px;color:${p.axis}">${fmtPeriod(labels[i])}</div>${
              isFc
                ? row(forecastName, p50[i], p.fc) + row("Верх коридора (P90)", p90[i], p.axis) + row("Низ коридора (P10)", p10[i], p.axis)
                : row("Факт", histData[i], p.hist)
            }</div>`;
          },
        },
        xAxis: {
          type: "category",
          data: labels,
          boundaryGap: false,
          axisLine: { lineStyle: { color: p.grid } },
          axisTick: { show: false },
          axisLabel: { color: p.axis, hideOverlap: true, formatter: (v: string) => fmtPeriod(v) },
        },
        yAxis: {
          type: "value",
          scale: !zeroLine,
          axisLabel: { color: p.axis, formatter: (v: number) => axisMoney(v) },
          splitLine: { lineStyle: { color: p.grid } },
        },
        series: [
          { name: "low", type: "line", data: p10, stack: "band", symbol: "none", lineStyle: { opacity: 0 }, silent: true, tooltip: { show: false } },
          { name: "Коридор P10–P90", type: "line", data: spread, stack: "band", symbol: "none", lineStyle: { opacity: 0 }, areaStyle: { color: p.band }, silent: true },
          ...(nh
            ? [
                {
                  name: "Факт",
                  type: "line",
                  data: histData,
                  symbol: "none",
                  lineStyle: { color: p.hist, width: 1.8 },
                  itemStyle: { color: p.hist },
                  markLine: {
                    silent: true,
                    symbol: "none",
                    label: { formatter: "прогноз", color: p.axis, position: "insideEndTop" },
                    lineStyle: { color: p.axis, type: "dotted" },
                    data: [{ xAxis: last }],
                  },
                },
              ]
            : []),
          {
            name: forecastName,
            type: "line",
            data: p50,
            symbol: "circle",
            symbolSize: 5,
            lineStyle: { color: p.fc, width: 2, type: "dashed" },
            itemStyle: { color: p.fc },
            z: 3,
            ...(zeroLine
              ? { markLine: { silent: true, symbol: "none", label: { show: false }, lineStyle: { color: p.loss, type: "solid", width: 1.2 }, data: [{ yAxis: 0 }] } }
              : {}),
          },
        ],
      };
    },
    [history, forecast, zeroLine, forecastName],
  );
  return (
    <div data-testid={testId}>
      <Chart build={build} deps={[build]} label={label} height={height} />
    </div>
  );
}

export function Legend({ cash = false }: { cash?: boolean }) {
  return (
    <ul className="flex flex-wrap gap-x-5 gap-y-1 text-[13px] text-ink2" aria-label="Обозначения">
      {!cash && (
        <li className="flex items-center gap-2">
          <span aria-hidden="true" className="h-0.5 w-5 bg-[var(--chart-hist)]" />
          Факт
        </li>
      )}
      <li className="flex items-center gap-2">
        <span aria-hidden="true" className="w-5 border-t-2 border-dashed border-[var(--chart-fc)]" />
        {cash ? "Остаток, средний путь (P50)" : "Прогноз (P50)"}
      </li>
      <li className="flex items-center gap-2">
        <span aria-hidden="true" className="h-3 w-5 rounded-sm bg-[var(--chart-band)]" />
        {cash ? "Коридор P10–P90" : "Коридор P10–P90"}
      </li>
    </ul>
  );
}
