import { expect, test, type Page } from "@playwright/test";

/** Этап 10: демо без регистрации, тур, уведомления, настройки, отчёт PDF, справка, админка, удаление аккаунта.
 *  Пользователи e2e-admin@example.com и e2e-notify@example.com заранее созданы скриптом подготовки тестовой базы (пароль – тестовый). */
const password = "e2e-password-123";
const H = { "X-Requested-With": "civion", Accept: "application/json" };

async function login(page: Page, email: string) {
  await page.goto("/login");
  await page.getByLabel("Почта").fill(email);
  await page.getByLabel("Пароль").fill(password);
  await page.getByRole("button", { name: "Войти" }).click();
  await expect(page).toHaveURL(/\/app/);
}

test("демо для анонима: «Посмотреть демо» → только чтение, баннер, регистрация доступна", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "Посмотреть демо" }).first().click();
  await expect(page).toHaveURL(/\/app$/, { timeout: 60_000 });
  await expect(page.getByTestId("guest-banner")).toContainText("демо");
  await expect(page.getByRole("heading", { level: 1, name: "Пульс бизнеса" })).toBeVisible();
  await expect(page.getByTestId("business-switcher")).toContainText("демо");
  // менять нельзя: API отвечает 403
  const r = await page.request.post("/api/businesses", { headers: { ...H, "Content-Type": "application/json" }, data: { name: "Хак" } });
  expect(r.status()).toBe(403);
  // отчёты и настройки уведомлений гостю недоступны
  await page.goto("/app/reports");
  await expect(page.getByText("отчёты недоступны")).toBeVisible();
  // гость может перейти к регистрации
  await page.getByRole("link", { name: /Зарегистрироваться/ }).click();
  await expect(page).toHaveURL(/\/register$/);
});

test.describe("тур при первом входе", () => {
  test.use({ storageState: { cookies: [], origins: [] } }); // без отключения тура
  test("5 шагов, закрытие запоминается на пользователя", async ({ page }) => {
    const email = `tour-${Date.now()}@example.com`;
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/register");
    await page.getByLabel("Почта").fill(email);
    await page.getByLabel("Пароль").fill(password);
    await page.getByRole("checkbox").check();
    await page.getByRole("button", { name: "Создать аккаунт" }).click();
    await expect(page).toHaveURL(/\/app$/);
    const tour = page.getByTestId("tour");
    await expect(tour).toBeVisible();
    await expect(tour).toContainText("Пульс бизнеса");
    for (const title of ["Мои данные", "Прогноз", "План действий"]) {
      await page.getByTestId("tour-next").click();
      await expect(tour).toContainText(title);
    }
    await page.getByTestId("tour-next").click();
    await expect(tour).toContainText("Шаг 5 из 5");
    await page.getByTestId("tour-done").click();
    await expect(tour).toHaveCount(0);
    await page.reload();
    await expect(page.getByRole("heading", { level: 1, name: "Пульс бизнеса" })).toBeVisible();
    await expect(page.getByTestId("tour")).toHaveCount(0);
    // повторный показ из настроек
    await page.goto("/app/settings");
    await page.getByRole("button", { name: /Показать тур/ }).click();
    await expect(page.getByTestId("tour")).toBeVisible();
    await page.getByTestId("tour-skip").click();
  });
});

test("уведомления: значок, лента, фильтры, «прочитано», всё прочитано; настройки каналов", async ({ page }) => {
  await login(page, "e2e-notify@example.com");
  await expect(page.getByTestId("bell-count")).toHaveText("4");
  await page.getByTestId("bell").click();
  await expect(page).toHaveURL(/\/app\/notifications$/);
  await expect(page.getByTestId("notice-list").locator("article")).toHaveCount(4);
  await page.getByRole("button", { name: "Налоги и законы" }).click();
  await expect(page.getByTestId("notice-list").locator("article")).toHaveCount(1);
  await expect(page.getByText("Порог УСН близко")).toBeVisible();
  await page.getByRole("button", { name: "Все", exact: true }).click();
  await page.getByTestId("notice-list").locator("article").first().getByRole("button", { name: "Прочитано" }).click();
  await expect(page.getByTestId("bell-count")).toHaveText("3");
  await page.getByRole("button", { name: /Только непрочитанные/ }).click();
  await expect(page.getByTestId("notice-list").locator("article")).toHaveCount(3);
  await page.getByTestId("read-all").click();
  await expect(page.getByTestId("bell-count")).toHaveCount(0);
  await expect(page.getByText("Ничего не найдено")).toBeVisible();

  // настройки: канал «Почта», частота, тихие часы, сохранение
  await page.goto("/app/settings");
  await page.getByTestId("ch-email").click();
  await expect(page.getByTestId("prefs-status")).toContainText("Сохранено");
  await page.getByRole("button", { name: "сразу" }).click();
  await page.getByLabel("Тихие часы с").fill("22:00");
  await page.getByLabel("Тихие часы до").fill("08:00");
  await expect(page.getByTestId("prefs-status")).toContainText("Сохранено");
  await page.reload();
  await expect(page.getByTestId("ch-email")).toBeChecked();
  await expect(page.getByLabel("Тихие часы с")).toHaveValue("22:00");
  await expect(page.getByTestId("ch-telegram")).toBeDisabled(); // не привязан
  await expect(page.getByText("пока не подключён")).toBeVisible(); // токена бота нет
});

test("отчёт PDF: заказ, готовность, скачивание; доступ только владельцу", async ({ page, request }) => {
  test.setTimeout(240_000);
  await login(page, "e2e-notify@example.com");
  await page.goto("/app/reports");
  await page.getByTestId("order-report").click();
  const dl = page.getByTestId("report-download");
  await expect(dl).toBeVisible({ timeout: 180_000 });
  const href = await dl.getAttribute("href");
  const res = await page.request.get(href!);
  expect(res.status()).toBe(200);
  expect(res.headers()["content-type"]).toBe("application/pdf");
  const body = await res.body();
  expect(body.subarray(0, 4).toString()).toBe("%PDF");
  expect(body.length).toBeGreaterThan(10_000);
  await expect(page.getByTestId("report-list")).toContainText("стр.");
  // без входа – 401
  const anon = await request.get(href!);
  expect(anon.status()).toBe(401);
});

test("справка: разделы, поиск, методология", async ({ page }) => {
  await login(page, "e2e-notify@example.com");
  await page.goto("/app/help");
  await expect(page.getByRole("heading", { level: 1, name: "Помощь" })).toBeVisible();
  await expect(page.getByTestId("help-sections")).toContainText("Быстрый старт");
  await page.getByTestId("help-search").fill("интервал");
  await expect(page.getByTestId("help-sections")).toContainText("P10");
  await page.getByTestId("help-search").fill("абракадабраабракадабра");
  await expect(page.getByTestId("help-empty")).toBeVisible();
  await page.getByTestId("help-search").fill("");
  await page.getByRole("button", { name: "Методология и источники" }).click();
  await expect(page.getByText("Источники данных и расписание обновления")).toBeVisible();
});

test("админка: источники, запуски, дрейф, очередь, пользователи; обычному пользователю – нет доступа", async ({ page }) => {
  await login(page, "e2e-notify@example.com");
  await page.goto("/app/admin");
  await expect(page.getByText("Нет доступа")).toBeVisible();
  await page.getByTestId("user-menu").click();
  await page.getByTestId("logout").click();
  await login(page, "e2e-admin@example.com");
  await page.goto("/app/admin");
  const panel = page.getByTestId("admin-panel");
  await expect(panel).toBeVisible();
  await expect(panel.getByRole("heading", { name: "Свежесть источников данных" })).toBeVisible();
  await expect(page.getByTestId("admin-sources").locator("tbody tr").first()).toBeVisible();
  await expect(panel.getByRole("heading", { name: /Точность макромоделей/ })).toBeVisible();
  await expect(page.getByTestId("admin-jobs-counts")).toContainText("failed");
  await expect(page.getByTestId("admin-users-counts")).toContainText("всего");
  await expect(panel.getByText("e2e-notify@example.com")).toBeVisible();
});

test("удаление аккаунта: выгрузка данных, пароль, данные и вход исчезают", async ({ page }) => {
  const email = `del-${Date.now()}@example.com`;
  await page.goto("/register");
  await page.getByLabel("Почта").fill(email);
  await page.getByLabel("Пароль").fill(password);
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Создать аккаунт" }).click();
  await expect(page).toHaveURL(/\/app$/);
  const created = await page.request.post("/api/businesses", { headers: { ...H, "Content-Type": "application/json" }, data: { name: "Удаляемый бизнес" } });
  expect(created.ok()).toBeTruthy();

  await page.goto("/app/settings");
  // выгрузка: zip
  const exp = await page.request.get("/api/me/export");
  expect(exp.status()).toBe(200);
  expect(exp.headers()["content-type"]).toBe("application/zip");
  // неверный пароль
  await page.getByTestId("delete-open").click();
  await page.locator("#del-pwd").fill("wrong-password-123");
  await page.getByTestId("delete-confirm").click();
  await expect(page.getByText("Неверный пароль")).toBeVisible();
  await page.locator("#del-pwd").fill(password);
  await page.getByTestId("delete-confirm").click();
  await expect(page).toHaveURL(/\/$/);
  // сессии нет, входа нет
  const me = await page.request.get("/api/auth/me");
  expect(me.status()).toBe(401);
  const lg = await page.request.post("/api/auth/login", { headers: { ...H, "Content-Type": "application/json" }, data: { email, password } });
  expect(lg.status()).toBe(401);
});
