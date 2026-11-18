import { expect, test } from "@playwright/test";

const email = `e2e-${Date.now()}@example.com`;
const password = "e2e-password-123";

test("лендинг → регистрация → приложение → рынок и макро → тема → выход", async ({ page }) => {
  // лендинг
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1, name: /Будущее бизнеса/ })).toBeVisible();

  // «Войти» ведёт на /login
  await page.getByRole("banner").getByRole("link", { name: "Войти" }).click();
  await expect(page).toHaveURL(/\/login$/);

  // регистрация (согласие обязательно)
  await page.getByRole("link", { name: "Зарегистрироваться" }).click();
  await expect(page).toHaveURL(/\/register$/);
  await page.getByLabel("Почта").fill(email);
  await page.getByLabel("Пароль").fill(password);
  await page.getByRole("button", { name: "Создать аккаунт" }).click();
  await expect(page.locator("form [role=alert]")).toContainText("согласие");
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Создать аккаунт" }).click();

  // попали в приложение
  await expect(page).toHaveURL(/\/app$/);
  await expect(page.getByRole("heading", { level: 1, name: "Пульс бизнеса" })).toBeVisible();
  await expect(page.getByTestId("user-menu")).toContainText(email);

  // Рынок и макро
  await page.getByRole("link", { name: "Рынок и макро" }).first().click();
  await expect(page).toHaveURL(/\/app\/market$/);
  await expect(page.getByRole("heading", { name: "Цены" })).toBeVisible();
  await expect(page.getByText("скоро").first()).toBeVisible(); // выключенные цели помечены

  // карточка показателя → график
  await page.getByTestId("target-cpi_yoy_ru").click();
  await expect(page).toHaveURL(/\/app\/market\/cpi_yoy_ru$/);
  const chart = page.getByTestId("forecast-chart").locator("canvas").first();
  await expect(chart).toBeVisible();
  await expect(page.getByTestId("accuracy-text")).toContainText("ошибка прогноза в среднем");
  await page.getByRole("button", { name: "6 мес." }).click();
  await expect(page.getByRole("button", { name: "6 мес." })).toHaveAttribute("aria-pressed", "true");

  // переключение темы
  const html = page.locator("html");
  await expect(html).toHaveAttribute("data-theme", "dark");
  await page.getByTestId("theme-toggle").click();
  await expect(html).toHaveAttribute("data-theme", "light");
  expect(await page.evaluate(() => localStorage.getItem("civion-theme"))).toBe("light");
  await page.reload();
  await expect(html).toHaveAttribute("data-theme", "light");
  await expect(page.getByTestId("forecast-chart").locator("canvas").first()).toBeVisible();

  // выход
  await page.getByTestId("user-menu").click();
  await page.getByTestId("logout").click();
  await expect(page).toHaveURL(/\/login$/);
  await page.goto("/app/market");
  await expect(page).toHaveURL(/\/login\?next=%2Fapp%2Fmarket$/);
});

test("вход существующим пользователем и возврат на запрошенную страницу", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Почта").fill(email);
  await page.getByLabel("Пароль").fill("wrong-password-1");
  await page.getByRole("button", { name: "Войти" }).click();
  await expect(page.locator("form [role=alert]")).toContainText("Неверная почта или пароль");

  await page.goto("/app/market/key_rate");
  await expect(page).toHaveURL(/\/login\?next=/);
  await page.getByLabel("Почта").fill(email);
  await page.getByLabel("Пароль").fill(password);
  await page.getByRole("button", { name: "Войти" }).click();
  await expect(page).toHaveURL(/\/app\/market\/key_rate$/);
  await expect(page.getByText("Это сценарии, а не прогноз")).toBeVisible();
  await expect(page.getByTestId("forecast-chart").locator("canvas").first()).toBeVisible();
});
