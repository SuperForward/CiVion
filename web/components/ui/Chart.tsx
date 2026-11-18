"use client";

import dynamic from "next/dynamic";
import { Skeleton } from "./primitives";
import type { ChartProps } from "./ChartImpl";

/** Обёртка над ECharts: грузится только в браузере, цвета берёт из токенов темы. */
export const Chart = dynamic<ChartProps>(() => import("./ChartImpl"), {
  ssr: false,
  loading: () => <Skeleton className="h-[380px] w-full" />,
});

export type { Palette } from "./ChartImpl";
