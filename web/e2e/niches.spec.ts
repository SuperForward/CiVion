import { expect, test } from "@playwright/test";

const email = `niche-${Date.now()}@example.com`;
const password = "e2e-password-123";

test("анкета подбирает ОКВЭД → «Ниши»: карточка, календарь, смежные, карта; демо: сезонность в «Прогнозе»", async ({ page }) => {
  test.setTimeout(240_000);
  await page.setViewportSize({ width: 1360, height: 900 });

  await page.goto("/register");
  await page.getByLabel("Почта").fill(email);
  await page.getByLabel("Пароль").fill(password);
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Создать аккаунт" }).click();
  await expect(page).toHaveURL(/\/app$/);

  // шаг 1: описание своими словами -> три подсказки ОКВЭД -> подтверждение
  await page.getByRole("link", { name: "Заполнить анкету" }).click();
  await page.getByLabel("Название бизнеса").fill("Ромашка (ниши e2e)");
  await page.getByLabel("Чем вы занимаетесь – своими словами").fill("Продаю букеты и комнатные растения в небольшом павильоне у метро.");
  await page.getByTestId("okved-suggest-btn").click();
  const box = page.getByTestId("okved-suggestions");
  await expect(box).toBeVisible();
  await expect(box.locator('input[type="radio"]')).toHaveCount(3);
  await page.getByTestId("okved-option-47.76").check();
  await expect(page.getByTestId("okved-confirmed")).toContainText("Основной вид: 47.76");
  await page.screenshot({ path: "e2e/screenshots/niches-onboarding-suggest.png", fullPage: true });
  await page.getByTestId("onboarding-next").click();

  // шаг 2: город
  await expect(page.getByTestId("onboarding-step")).toContainText("Шаг 2 из 5");
  await page.getByLabel("Город").selectOption({ label: "Казань" });
  await page.getByTestId("onboarding-next").click();
  await expect(page.getByTestId("onboarding-step")).toContainText("Шаг 3 из 5");

  // «Ниши»: карточка вашей ниши
  await page.goto("/app/niches");
  await expect(page.getByRole("heading", { level: 1, name: "Ниши" })).toBeVisible();
  await expect(page.getByTestId("card-okved")).toContainText("47.76");
  await expect(page.getByTestId("niche-city")).toHaveValue("kazan");
  const gauges = page.getByTestId("gauges");
  await expect(gauges.locator('[data-testid^="gauge-"][data-testid$="demand"], [data-testid="gauge-demand"]').first()).toBeVisible();
  for (const id of ["demand", "margin_pressure", "competition", "pricing_window", "season_phase"]) {
    await expect(page.getByTestId(`gauge-${id}`)).toBeVisible();
    await expect(page.getByTestId(`gauge-${id}-why`)).not.toBeEmpty();
  }

  // сезонный календарь: 12 месяцев, пики, праздники, источники
  const strip = page.getByTestId("season-strip");
  await expect(strip.locator('[data-testid^="season-m"]')).toHaveCount(12);
  await expect(strip).toContainText("Пики:");
  await expect(page.getByTestId("season-events")).toContainText("8 марта");
  await expect(page.getByTestId("season-sources")).toContainText("Уверенность");

  // смежные ниши: пять, у каждой причина
  const adj = page.getByTestId("adjacent-list").locator("li");
  await expect(adj).toHaveCount(5);
  for (let i = 0; i < 5; i++) await expect(page.getByTestId(`adjacent-${i}`)).toContainText(/%|покупател|сезон|закуп/);

  // карта ниш
  const dots = page.locator('[data-testid^="map-dot-"]');
  await expect.poll(async () => dots.count()).toBeGreaterThan(50);
  await dots.nth(5).hover({ force: true });
  await expect(page.getByTestId("map-tooltip")).toBeVisible();
  await page.screenshot({ path: "e2e/screenshots/niches-card-map.png", fullPage: true });

  // поиск и выбор ниши на карте
  await page.getByTestId("niche-search").fill("кофейн");
  const first = page.getByTestId("niche-search-results").locator("button").first();
  await expect(first).toBeVisible();
  await first.click();
  await expect(page.getByTestId("card-okved")).not.toContainText("47.76");

  // смена города
  await page.getByTestId("niche-city").selectOption("moscow");
  await expect(page.getByRole("heading", { level: 2, name: /Карта ниш: Москва/ })).toBeVisible();
  await page.screenshot({ path: "e2e/screenshots/niches-moscow.png", fullPage: true });

  // демо-бизнес: сезонность и её источники – в «Прогнозе» и на «Пульсе»
  await page.goto("/app/onboarding?new=1");
  await page.getByTestId("onboarding-demo").click();
  await expect(page).toHaveURL(/\/app$/);
  await page.goto("/app/forecast");
  await expect(page.getByTestId("forecast-season")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByTestId("forecast-season").locator('[data-testid^="season-m"]')).toHaveCount(12);
  await expect(page.getByTestId("season-sources")).toContainText(/Календарные события|Google Trends/);
  await page.screenshot({ path: "e2e/screenshots/niches-forecast-season.png", fullPage: true });
  await page.goto("/app");
  await expect(page.getByTestId("pulse-season")).toBeVisible({ timeout: 60_000 });
});
