import path from "node:path";
import { expect, test } from "@playwright/test";

const email = `biz-${Date.now()}@example.com`;
const password = "e2e-password-123";
const fixtures = path.resolve(__dirname, "../../tests/fixtures/business");

test("регистрация → анкета (5 шагов) → загрузка продаж и выписки → Пульс и Прогноз → демо", async ({ page }) => {
  test.setTimeout(240_000);

  // регистрация
  await page.goto("/register");
  await page.getByLabel("Почта").fill(email);
  await page.getByLabel("Пароль").fill(password);
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Создать аккаунт" }).click();
  await expect(page).toHaveURL(/\/app$/);
  await expect(page.getByRole("heading", { level: 1, name: "Пульс бизнеса" })).toBeVisible();

  // пока бизнеса нет – приглашение заполнить анкету
  await page.getByRole("link", { name: "Заполнить анкету" }).click();
  await expect(page).toHaveURL(/\/app\/onboarding$/);

  // шаг 1: название и описание
  await expect(page.getByTestId("onboarding-step")).toContainText("Шаг 1 из 5");
  await page.getByLabel("Название бизнеса").fill("Ромашка (e2e)");
  await page.getByLabel("Чем вы занимаетесь – своими словами").fill("Продаю цветы и подарки в Казани, закупаю в Голландии и Китае.");
  await page.getByTestId("onboarding-next").click();

  // шаг 2: город, форма, режим, штат
  await expect(page.getByTestId("onboarding-step")).toContainText("Шаг 2 из 5");
  await page.getByLabel("Город").selectOption({ label: "Казань" });
  await page.getByLabel("ООО").check();
  await page.getByLabel("Налоговый режим").selectOption("УСН 6%");
  await page.getByLabel("Штат, человек").fill("6");
  await page.getByTestId("onboarding-next").click();

  // шаг 3: валюты закупок (сумма должна быть 100%)
  await expect(page.getByTestId("onboarding-step")).toContainText("Шаг 3 из 5");
  await page.getByLabel("RUB, %").fill("50");
  await page.getByLabel("USD, %").fill("30");
  await page.getByTestId("onboarding-next").click();
  await expect(page.locator("section [role=alert]")).toContainText("в сумме 100%");
  await page.getByLabel("RUB, %").fill("40");
  await page.getByLabel("USD, %").fill("30");
  await page.getByLabel("CNY, %").fill("20");
  await page.getByLabel("EUR, %").fill("10");
  await page.getByLabel("Доля импорта в ваших закупках, %").fill("60");
  await page.getByLabel("Доля импорта у конкурентов, %").fill("85");
  await page.getByTestId("onboarding-next").click();

  // шаг 4: затраты, кредит, остаток
  await expect(page.getByTestId("onboarding-step")).toContainText("Шаг 4 из 5");
  const costs: [string, string][] = [
    ["Закупка товара, %", "55"],
    ["Логистика, %", "5"],
    ["Аренда, %", "12"],
    ["ФОТ (зарплаты), %", "18"],
    ["Энергия и коммунальные, %", "3"],
    ["Прочее, %", "7"],
  ];
  for (const [label, v] of costs) await page.getByLabel(label).fill(v);
  await page.getByLabel("Сумма кредита, ₽").fill("1000000");
  await page.getByLabel("Ставка, % годовых").fill("20");
  await page.getByLabel("Ставка плавающая").check();
  await page.getByLabel("Остаток денег на счёте, ₽").fill("300000");
  await page.getByTestId("onboarding-next").click();

  // шаг 5: загрузка продаж (шаблон xlsx) и выписки 1С (windows-1251)
  await expect(page.getByTestId("onboarding-step")).toContainText("Шаг 5 из 5");
  await page.getByTestId("file-input").setInputFiles([
    path.join(fixtures, "sales_template_filled.xlsx"),
    path.join(fixtures, "bank_1c_cp1251.txt"),
  ]);
  await expect(page.getByTestId("upload-log")).toContainText("Принят как «Продажи»");
  await expect(page.getByTestId("upload-log")).toContainText("Принят как «Выписка 1С»");
  await page.getByTestId("onboarding-next").click(); // «Готово»
  await expect(page).toHaveURL(/\/app$/);

  // «Мои данные»: оба файла обработаны
  await page.goto("/app/data");
  const rows = page.getByTestId("upload-row");
  await expect(rows).toHaveCount(2);
  for (let i = 0; i < 2; i++) await expect(rows.nth(i).getByTestId("upload-status")).toHaveText("обработан", { timeout: 60_000 });
  await expect(page.getByTestId("template-sales")).toBeVisible();

  // Пульс: риск кассового разрыва и прогноз выручки
  await page.goto("/app");
  await expect(page.getByTestId("cash-risk")).toHaveText(/\d+%/, { timeout: 60_000 });
  await expect(page.getByTestId("cash-month")).toBeVisible();
  await expect(page.getByTestId("pulse-chart").locator("canvas").first()).toBeVisible();
  await expect(page.getByTestId("rev-3m")).toContainText("млн");
  await expect(page.getByTestId("top-factors").locator("li")).toHaveCount(3);

  // Прогноз: график и «что если» – ползунок доллара меняет эффект
  await page.getByRole("link", { name: "Прогноз" }).first().click();
  await expect(page).toHaveURL(/\/app\/forecast$/);
  await expect(page.getByTestId("forecast-fan").locator("canvas").first()).toBeVisible();
  await expect(page.getByTestId("honesty")).toContainText("опирается на 8");
  await page.getByRole("button", { name: "12 мес." }).click();
  await expect(page.getByRole("button", { name: "12 мес." })).toHaveAttribute("aria-pressed", "true");
  const total = page.getByTestId("whatif-total");
  await expect(total).toContainText("₽", { timeout: 30_000 });
  const before = (await total.innerText()).trim();
  const usd = page.getByTestId("slider-usd");
  const min = Number(await usd.getAttribute("min"));
  const max = Number(await usd.getAttribute("max"));
  await usd.fill(String(Math.round(max * 0.95)));
  await expect(total).not.toHaveText(before, { timeout: 30_000 });
  const high = (await total.innerText()).trim();
  await usd.fill(String(Math.round(min * 1.05)));
  await expect(total).not.toHaveText(high, { timeout: 30_000 });

  // удаление загрузки убирает её из списка
  await page.goto("/app/data");
  await page.getByRole("button", { name: /Удалить продажи|Удалить sales/ }).first().click();
  await page.getByRole("button", { name: "Да, удалить" }).click();
  await expect(page.getByTestId("upload-row")).toHaveCount(1);

  // демо: открывается из переключателя, только чтение
  await page.getByTestId("business-switcher").click();
  await page.getByTestId("open-demo").click();
  await expect(page).toHaveURL(/\/app$/);
  await expect(page.getByTestId("business-switcher")).toContainText("демо");
  await expect(page.getByRole("note")).toContainText("Это демо");
  await expect(page.getByTestId("cash-risk")).toHaveText(/\d+%/, { timeout: 60_000 });
  await page.goto("/app/data");
  await expect(page.getByTestId("upload-zone")).toHaveCount(0);
});
