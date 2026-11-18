"use client";

import { useMemo, useState } from "react";
import { macro, type MacroForecast, type MacroTarget } from "@/lib/api";
import { fmtDate, fmtFixed, fmtNum, fmtPeriod, fmtSigned } from "@/lib/format";
import { betterThan, metricOf } from "@/lib/market";
import { useAsync } from "@/lib/useAsync";
import { Chart, type Palette } from "@/components/ui/Chart";
import { Chip, ErrorState, GlassCard, Skeleton, StatTile } from "@/components/ui/primitives";

const HORIZONS = [1, 3, 6, 12] as const;
const RANGES = [
  { id: 36, label: "3 года" },
  { id: 60, label: "5 лет" },
  { id: 0, label: "Вся история" },
] as const;

function Select({ label, value, onChange, children }: { label: string; value: string; onChange: (v: string) => void; children: React.ReactNode }) {
  return (
    <label className="grid gap-1 text-[13px] text-ink3">
      {label}
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="h-10 min-w-[220px] rounded-lg border border-line bg-surface px-3 text-[15px] text-ink outline-none focus:border-cyan"
      >
        {children}
      </select>
    </label>
  );
}

export function ForecastView({ target }: { target: MacroTarget }) {
  const regional = target.level === "region";
  const ents = useAsync((s) => (regional ? macro.entities(target.id, s) : Promise.resolve([])), [target.id]);
  const [entity, setEntity] = useState<string | null>(null);
  const [h, setH] = useState<number>(3);
  const [range, setRange] = useState<number>(60);

  const entities = ents.data ?? [];
  // регион по умолчанию: Москва (ОКАТО 45), иначе первый в списке
  const effective = !regional ? undefined : (entity ?? (entities.find((e) => e.entity === "45") ?? entities[0])?.entity);

  const f = useAsync(
    (s) => (regional && !effective ? Promise.resolve(null) : macro.forecast(target.id, effective, s)),
    [target.id, effective],
  );

  if (regional && ents.loading) return <LoadingDetail />;
  if (regional && ents.error) return <ErrorState message={ents.error.message} onRetry={ents.reload} />;

  return (
    <div className="grid gap-6">
      <div className="flex flex-wrap items-end gap-x-6 gap-y-4">
        {regional && (
          <Select label="Регион" value={effective ?? ""} onChange={setEntity}>
            {[...entities].sort((a, b) => a.name.localeCompare(b.name, "ru")).map((e) => (
              <option key={e.entity} value={e.entity}>
                {e.name}
              </option>
            ))}
          </Select>
        )}
        <div className="grid gap-1.5">
          <span className="text-[13px] text-ink3" id="hz-l">
            Горизонт прогноза
          </span>
          <div className="flex gap-1.5" role="group" aria-labelledby="hz-l">
            {HORIZONS.map((x) => (
              <Chip key={x} active={h === x} onClick={() => setH(x)}>
                {x} мес.
              </Chip>
            ))}
          </div>
        </div>
        <div className="grid gap-1.5">
          <span className="text-[13px] text-ink3" id="rg-l">
            История на графике
          </span>
          <div className="flex gap-1.5" role="group" aria-labelledby="rg-l">
            {RANGES.map((x) => (
              <Chip key={x.id} active={range === x.id} onClick={() => setRange(x.id)}>
                {x.label}
              </Chip>
            ))}
          </div>
        </div>
      </div>

      {f.loading && !f.data ? (
        <LoadingDetail />
      ) : f.error || !f.data ? (
        <ErrorState message={f.error?.message} onRetry={f.reload} />
      ) : (
        <Body f={f.data} h={h} range={range} />
      )}
    </div>
  );
}

function LoadingDetail() {
  return (
    <div className="grid gap-4" role="status" aria-label="Загрузка прогноза">
      <div className="grid gap-4 sm:grid-cols-3">
        {[0, 1, 2].map((i) => (
          <Skeleton key={i} className="h-24" />
        ))}
      </div>
      <Skeleton className="h-[380px] w-full" />
      <Skeleton className="h-48 w-full" />
    </div>
  );
}

function Body({ f, h, range }: { f: MacroForecast; h: number; range: number }) {
  const unit = f.unit ?? "";
  const hist = useMemo(() => f.history.filter((p) => p.value !== null), [f.history]);
  const shown = range > 0 ? hist.slice(-range) : hist;
  const fc = useMemo(() => f.forecast.filter((p) => p.horizon <= h), [f.forecast, h]);
  const last = hist.at(-1);
  const target = fc.at(-1);

  const build = useMemo(
    () => (p: Palette) => {
      const labels = [...shown.map((x) => x.period), ...fc.map((x) => x.period)];
      const nh = shown.length;
      const pad = (arr: (number | null)[]) => [...arr, ...Array(Math.max(0, labels.length - arr.length)).fill(null)] as (number | null)[];
      const histData = pad(shown.map((x) => x.value));
      const lastIdx = nh - 1;
      // прогноз стартует от последней точки истории, чтобы линии были соединены
      const p50 = labels.map((_, i) => (i === lastIdx ? (shown[lastIdx]?.value ?? null) : i > lastIdx ? (fc[i - nh]?.p50 ?? null) : null));
      const p10 = labels.map((_, i) => (i === lastIdx ? (shown[lastIdx]?.value ?? null) : i > lastIdx ? (fc[i - nh]?.p10 ?? null) : null));
      const p90 = labels.map((_, i) => (i === lastIdx ? (shown[lastIdx]?.value ?? null) : i > lastIdx ? (fc[i - nh]?.p90 ?? null) : null));
      const spread = p90.map((v, i) => (v === null || p10[i] === null ? null : v - (p10[i] as number)));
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
            const arr = raw as { dataIndex: number }[];
            const i = arr[0]?.dataIndex ?? 0;
            const row = (name: string, v: number | null, c: string) =>
              v === null ? "" : `<div style="display:flex;justify-content:space-between;gap:16px"><span style="color:${c}">${name}</span><b>${fmtNum(v, 2)}</b></div>`;
            const isFc = i > lastIdx;
            return `<div style="min-width:170px"><div style="margin-bottom:4px;color:${p.axis}">${fmtPeriod(labels[i])}</div>${
              isFc
                ? row("Прогноз (P50)", p50[i], p.fc) + row("Верх интервала (P90)", p90[i], p.axis) + row("Низ интервала (P10)", p10[i], p.axis)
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
          scale: true,
          name: unit,
          nameTextStyle: { color: p.axis, align: "left" },
          axisLabel: { color: p.axis, formatter: (v: number) => fmtNum(v, 2) },
          splitLine: { lineStyle: { color: p.grid } },
        },
        series: [
          { name: "low", type: "line", data: p10, stack: "band", symbol: "none", lineStyle: { opacity: 0 }, silent: true, tooltip: { show: false } },
          { name: "Интервал P10–P90", type: "line", data: spread, stack: "band", symbol: "none", lineStyle: { opacity: 0 }, areaStyle: { color: p.band }, silent: true },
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
              data: [{ xAxis: lastIdx }],
            },
          },
          { name: "Прогноз (P50)", type: "line", data: p50, symbol: "circle", symbolSize: 6, lineStyle: { color: p.fc, width: 2, type: "dashed" }, itemStyle: { color: p.fc }, z: 3 },
        ],
      };
    },
    [shown, fc, unit],
  );

  const delta = target && last && target.p50 !== null && last.value !== null ? target.p50 - last.value : null;

  return (
    <>
      <div className="grid gap-4 sm:grid-cols-3">
        <StatTile label={`Последнее значение, ${fmtPeriod(last?.period)}`} value={fmtNum(last?.value, 2)} hint={unit} />
        <StatTile
          label={`Прогноз через ${h} мес., ${fmtPeriod(target?.period)}`}
          value={fmtNum(target?.p50, 2)}
          hint={delta === null ? unit : `${fmtSigned(delta, 2)} к последнему значению`}
        />
        <StatTile label="Интервал P10–P90" value={`${fmtNum(target?.p10, 2)} – ${fmtNum(target?.p90, 2)}`} hint="в 8 из 10 случаев факт попадал в такой коридор" />
      </div>

      <GlassCard as="section">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-[20px]">
            {f.entity_name && f.level === "region" ? `${f.entity_name}: история и прогноз` : "История и прогноз"}
          </h2>
          <ul className="flex flex-wrap gap-x-5 gap-y-1 text-[13px] text-ink2" aria-label="Обозначения">
            <li className="flex items-center gap-2"><span aria-hidden="true" className="h-0.5 w-5 bg-[var(--chart-hist)]" />Факт</li>
            <li className="flex items-center gap-2"><span aria-hidden="true" className="w-5 border-t-2 border-dashed border-[var(--chart-fc)]" />Прогноз (медиана P50)</li>
            <li className="flex items-center gap-2"><span aria-hidden="true" className="h-3 w-5 rounded-sm bg-[var(--chart-band)]" />Интервал P10–P90</li>
          </ul>
        </div>
        <div data-testid="forecast-chart">
          <Chart build={build} deps={[build]} label={`График: история и прогноз, ${f.name}`} height={380} />
        </div>
      </GlassCard>

      <Accuracy f={f} h={h} />

      <footer className="grid gap-1.5 text-[13px] leading-relaxed text-ink3">
        <p>
          Источник: {f.source}. Данные обновлены {fmtDate(f.data_updated_at)}; последний период — {fmtPeriod(f.last_period)}; прогноз построен от {fmtPeriod(f.forecast_origin)}.
        </p>
        <p>{f.note} Основной прогноз — среднее нескольких моделей: так он реже ошибается сильно, чем любая отдельная.</p>
        {f.run_id && <p>Версия расчёта: {f.run_id}.</p>}
      </footer>
    </>
  );
}

function Accuracy({ f, h }: { f: MacroForecast; h: number }) {
  const unit = f.unit ?? "";
  const me = metricOf(f.metrics, "mean_all", h);
  const sn = metricOf(f.metrics, "seasonal_naive", h) ?? metricOf(f.metrics, "naive", h);
  const pr = metricOf(f.metrics, "prophet", h);
  const vsSn = betterThan(me, sn);
  const vsPr = betterThan(me, pr);
  const phrase = (v: number | null, name: string) =>
    v === null ? null : v >= 0 ? `на ${fmtNum(v, 0)}% точнее, чем ${name}` : `на ${fmtNum(-v, 0)}% хуже, чем ${name}`;
  const cov = me?.coverage80;
  const horizons = [1, 3, 6, 12];

  return (
    <GlassCard as="section">
      <h2 className="mb-1 text-[20px]">Насколько прогнозу можно доверять</h2>
      <p className="mb-4 text-[14px] text-ink3">Оценка по прошлым прогнозам: модель «возвращали» в прошлое и сравнивали с тем, что случилось на самом деле.</p>
      {me && me.mae !== null ? (
        <p data-testid="accuracy-text" className="mb-5 max-w-3xl text-[17px] leading-snug">
          На {h} мес. вперёд ошибка прогноза в среднем {fmtNum(me.mae, 2)} {unit}
          {vsSn !== null && <>; это {phrase(vsSn, "простая модель «как в прошлом году»")}</>}
          {vsPr !== null && <> и {phrase(vsPr, "Prophet")}</>}.
          {cov !== null && cov !== undefined && <> Факт попадал в интервал P10–P90 в {fmtNum(cov * 100, 0)}% случаев (цель — 80%).</>}
          {f.level === "region" && <span className="text-ink3"> Оценка общая по всем регионам.</span>}
        </p>
      ) : (
        <p className="mb-5 text-ink2">Для этого горизонта оценка точности пока не рассчитана.</p>
      )}
      <div className="overflow-x-auto">
        <table className="w-full min-w-[640px] border-collapse text-left text-[14px]">
          <caption className="sr-only">Средняя ошибка прогноза (MAE) по горизонтам</caption>
          <thead>
            <tr className="border-b border-line text-ink3">
              <th scope="col" className="py-2 pr-3 font-normal">Горизонт</th>
              <th scope="col" className="py-2 pr-3 font-normal">Ошибка CiVion</th>
              <th scope="col" className="py-2 pr-3 font-normal">Простая модель</th>
              <th scope="col" className="py-2 pr-3 font-normal">Prophet</th>
              <th scope="col" className="py-2 pr-3 font-normal">Точнее простой модели</th>
              <th scope="col" className="py-2 font-normal">Попадание в интервал</th>
            </tr>
          </thead>
          <tbody>
            {horizons.map((x) => {
              const a = metricOf(f.metrics, "mean_all", x);
              const b = metricOf(f.metrics, "seasonal_naive", x) ?? metricOf(f.metrics, "naive", x);
              const c = metricOf(f.metrics, "prophet", x);
              const better = betterThan(a, b);
              return (
                <tr key={x} className={`border-b border-line/60 ${x === h ? "bg-glass" : ""}`} aria-current={x === h ? "true" : undefined}>
                  <th scope="row" className="py-2.5 pr-3 font-normal">{x} мес.</th>
                  <td className="py-2.5 pr-3 tabular-nums">{fmtFixed(a?.mae, 2)}</td>
                  <td className="py-2.5 pr-3 tabular-nums">{fmtFixed(b?.mae, 2)}</td>
                  <td className="py-2.5 pr-3 tabular-nums">{fmtFixed(c?.mae, 2)}</td>
                  <td className={`py-2.5 pr-3 tabular-nums ${better === null ? "" : better >= 0 ? "text-gain" : "text-loss"}`}>
                    {better === null ? "—" : `${fmtSigned(better, 0)}%`}
                  </td>
                  <td className="py-2.5 tabular-nums">{a?.coverage80 === null || a?.coverage80 === undefined ? "—" : `${fmtNum(a.coverage80 * 100, 0)}%`}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="mt-3 text-[13px] text-ink3">
        Ошибки — в единицах показателя ({unit || "ед."}), чем меньше, тем лучше. «Простая модель» повторяет значение того же месяца прошлого года.
      </p>
    </GlassCard>
  );
}
