import path from "node:path";
import { expect, test } from "@playwright/test";

const email = `tax-${Date.now()}@example.com`;
const password = "e2e-password-123";

test("налоги демо-бизнеса: таблица режимов, рекомендация, пороги, календарь, нормы и предупреждения", async ({ page }) => {
  test.setTimeout(180_000);
  await page.goto("/register");
  await page.getByLabel("Почта").fill(email);
  await page.getByLabel("Пароль").fill(password);
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Создать аккаунт" }).click();
  await expect(page).toHaveURL(/\/app$/);

  // демо открываем тем же запросом, что и кнопка переключателя, и выбираем его
  const demo = await page.evaluate(async () => {
    const r = await fetch("/api/demo", { method: "POST", headers: { "X-Requested-With": "civion", Accept: "application/json" } });
    const j = await r.json();
    localStorage.setItem("civion-business", String(j.id));
    return j;
  });
  expect(demo.is_demo).toBeTruthy();

  await page.goto("/app/taxes");
  await expect(page.getByRole("heading", { level: 1, name: "Налоги" })).toBeVisible();
  await expect(page.getByTestId("tax-disclaimer")).toContainText("Проверьте с бухгалтером");

  // таблица: 6 режимов × 2 формы
  const table = page.getByTestId("tax-table");
  await expect(table).toBeVisible();
  await expect(table.locator("tbody tr")).toHaveCount(6);
  await expect(table).toContainText("УСН 15%");
  await expect(table).toContainText("недоступно");
  await expect(table).toContainText("выгоднее всего");

  // рекомендация с суммой экономии в рублях
  const rec = page.getByTestId("recommendation");
  await expect(rec).toBeVisible();
  await expect(page.getByText("Экономия против текущего")).toBeVisible();
  await expect(page.locator("section", { hasText: "Экономия против текущего" }).first()).toContainText("₽");

  // состав нагрузки по клику на сумму, нормы и ссылки
  await page.getByTestId("cell-ООО-УСН 6%").click();
  await expect(page.getByTestId("tax-details-title")).toContainText("ООО · УСН 6%");
  await expect(page.getByText("Итого за год")).toBeVisible();
  await page.getByText(/Нормы и источники/).click();
  await expect(page.locator("a[href^='https://www.consultant.ru']").first()).toBeVisible();

  // пороги и календарь
  await expect(page.getByTestId("thresholds")).toContainText("Порог НДС для УСН");
  await expect(page.getByTestId("tax-calendar")).toBeVisible();
  await expect(page.getByTestId("tax-calendar").locator("li").first()).toContainText(/\d{1,2} \S+ \d{4}/);

  // непроверенные параметры помечены предупреждением
  await expect(page.getByTestId("unverified-list")).toBeVisible();
  await expect(page.getByTestId("unverified-icon").first()).toBeVisible();

  // ПСН: без стоимости патента просит ввести, с ней считает
  await page.getByTestId("cell-ИП-ПСН").click();
  await expect(page.getByTestId("tax-details-title")).toContainText("ИП · ПСН");
  await page.getByTestId("patent-input").fill("120000");
  await page.getByRole("button", { name: "Пересчитать ПСН" }).click();
  await expect(page.getByTestId("cell-ИП-ПСН")).toBeVisible();

  await page.screenshot({ path: path.resolve(__dirname, "screenshots/taxes-demo.png"), fullPage: true });
});
