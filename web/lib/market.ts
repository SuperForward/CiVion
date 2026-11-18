import type { Metric, MacroTarget } from "./api";

export type GroupId = "prices" | "money" | "fx" | "labour" | "demand";

export const GROUPS: { id: GroupId; title: string; lead: string; ids: string[] }[] = [
  {
    id: "prices",
    title: "Цены",
    lead: "Инфляция по России и регионам",
    ids: ["cpi_yoy_ru", "cpi_mom_ru", "cpi_mom_food_ru", "cpi_mom_nonfood_ru", "cpi_mom_services_ru", "cpi_mom_region", "cpi_mom_food_region", "cpi_mom_nonfood_region", "cpi_mom_services_region"],
  },
  { id: "money", title: "Деньги", lead: "Ключевая ставка Банка России", ids: ["key_rate"] },
  { id: "fx", title: "Валюта", lead: "Курсы валют и нефть: сценарии, а не прогноз", ids: ["usd", "cny", "eur", "brent"] },
  {
    id: "labour",
    title: "Труд",
    lead: "Зарплаты и рынок труда",
    ids: ["wage_bill_ndfl_ru", "wage_bill_ndfl_region", "wage_nominal_region", "wage_real_region", "unemployment_region", "labour_tension_region"],
  },
  { id: "demand", title: "Спрос", lead: "Потребление и торговля", ids: ["consumer_spending_region", "retail_turnover_region"] },
];

export function groupTargets(items: MacroTarget[]) {
  const used = new Set<string>();
  const out = GROUPS.map((g) => {
    const list = g.ids.map((id) => items.find((t) => t.id === id)).filter((t): t is MacroTarget => !!t);
    list.forEach((t) => used.add(t.id));
    return { ...g, items: list };
  });
  const rest = items.filter((t) => !used.has(t.id));
  if (rest.length) out[out.length - 1].items.push(...rest); // неизвестные цели – в «Спрос», чтобы не потерять
  return out.filter((g) => g.items.length);
}

/** Название без пояснения в скобках: «ИПЦ, услуги, Россия (индекс к пред. месяцу, %)» -> «ИПЦ, услуги, Россия». */
export function shortName(name: string): string {
  return name.split(" (")[0].trim();
}

export type Fresh = "fresh" | "late" | "none";
export function freshOf(t: MacroTarget): Fresh {
  if (t.freshness === "актуально") return "fresh";
  if (t.freshness === "просрочено") return "late";
  return "none";
}

export const FRESH_LABEL: Record<Fresh, string> = { fresh: "актуально", late: "данные запаздывают", none: "нет данных" };

export function isPercentUnit(unit: string | undefined): boolean {
  return !!unit && unit.includes("%");
}

/** Метрика модели на горизонте. */
export function metricOf(metrics: Metric[], model: string, h: number): Metric | undefined {
  return metrics.find((m) => m.model === model && Math.round(m.horizon) === h);
}

/** Насколько ошибка модели меньше ошибки базовой, в процентах (положительное – модель точнее). */
export function betterThan(mine: Metric | undefined, base: Metric | undefined): number | null {
  if (!mine || !base || mine.mae === null || base.mae === null || base.mae === 0) return null;
  return (1 - mine.mae / base.mae) * 100;
}

export const SCEN_ORDER = ["низкий", "базовый", "высокий"];
export const SCEN_TEXT: Record<string, string> = {
  низкий: "Нижняя граница того, что возможно: значение развивается к низу диапазона, который наблюдался в истории.",
  базовый: "Опорный вариант: ничего резко не меняется, отсчёт идёт от последнего известного значения.",
  высокий: "Верхняя граница того, что возможно: значение развивается к верху диапазона, который наблюдался в истории.",
};
