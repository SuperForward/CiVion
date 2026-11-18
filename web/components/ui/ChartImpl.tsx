"use client";

import { useEffect, useRef } from "react";
import * as echarts from "echarts/core";
import { LineChart } from "echarts/charts";
import { GridComponent, MarkLineComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import type { EChartsCoreOption } from "echarts/core";
import { useTheme } from "@/lib/theme";

echarts.use([LineChart, GridComponent, TooltipComponent, MarkLineComponent, CanvasRenderer]);

export type Palette = {
  hist: string;
  fc: string;
  band: string;
  grid: string;
  axis: string;
  ink: string;
  surface: string;
  steel: string;
  gain: string;
  loss: string;
};

function cssVar(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

/** Цвета графика берутся из токенов темы (белый/циан/сталь на тёмной, тёмные чернила на светлой). */
export function readPalette(): Palette {
  return {
    hist: cssVar("--chart-hist"),
    fc: cssVar("--chart-fc"),
    band: cssVar("--chart-band"),
    grid: cssVar("--chart-grid"),
    axis: cssVar("--chart-axis"),
    ink: cssVar("--ink"),
    surface: cssVar("--surface"),
    steel: cssVar("--steel"),
    gain: cssVar("--gain"),
    loss: cssVar("--loss"),
  };
}

export type ChartProps = {
  build: (p: Palette) => EChartsCoreOption;
  deps: unknown[];
  height?: number;
  label: string;
};

export default function ChartImpl({ build, deps, height = 380, label }: ChartProps) {
  const el = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const [theme] = useTheme();
  const buildRef = useRef(build);
  buildRef.current = build;

  useEffect(() => {
    if (!el.current) return;
    const c = echarts.init(el.current, undefined, { renderer: "canvas" });
    chart.current = c;
    const ro = new ResizeObserver(() => c.resize());
    ro.observe(el.current);
    return () => {
      ro.disconnect();
      c.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    // тема уже применена к <html> до этого эффекта (см. useTheme), палитру читаем заново
    chart.current?.setOption(buildRef.current(readPalette()), true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [theme, ...deps]);

  return <div ref={el} role="img" aria-label={label} style={{ height, width: "100%" }} />;
}
