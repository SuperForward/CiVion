import path from "node:path";
import fs from "node:fs";
import { expect, test } from "@playwright/test";

const email = `plan-${Date.now()}@example.com`;
const password = "e2e-password-123";
const fixtures = path.resolve(__dirname, "../../tests/fixtures/business");
const H = { "X-Requested-With": "civion", Accept: "application/json" };

test("план действий: список по срочности, «Сделано» переносит в историю, аргументы для цены копируются", async ({ page, context }) => {
  test.setTimeout(240_000);
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/register");
  await page.getByLabel("Почта").fill(email);
  await page.getByLabel("Пароль").fill(password);
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Создать аккаунт" }).click();
  await expect(page).toHaveURL(/\/app$/);

  // свой бизнес: Казань, ООО, УСН 6%, продажи из шаблона; действия появятся после прогноза (очередь задач)
  const created = await page.request.post("/api/businesses", {
    headers: { ...H, "Content-Type": "application/json" },
    data: { name: "Ромашка (план)", okved_main: "47.76", city_id: "kazan", legal_form: "ООО", tax_regime: "УСН 6%", employees: 6 },
  });
  expect(created.ok()).toBeTruthy();
  const biz = await created.json();
  const up = await page.request.post(`/api/businesses/${biz.id}/uploads`, {
    headers: H,
    multipart: {
      file: {
        name: "sales_template_filled.xlsx",
        mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        buffer: fs.readFileSync(path.join(fixtures, "sales_template_filled.xlsx")),
      },
    },
  });
  expect(up.ok()).toBeTruthy();
  await page.evaluate((id) => localStorage.setItem("civion-business", String(id)), biz.id);

  await expect(async () => {
    const r = await page.request.get(`/api/businesses/${biz.id}/actions`);
    expect(((await r.json()).items ?? []).length).toBeGreaterThan(0);
  }).toPass({ timeout: 150_000, intervals: [2000] });

  await page.goto("/app/plan");
  await expect(page.getByRole("heading", { level: 1, name: "План действий" })).toBeVisible();
  const cards = page.getByTestId("action-card");
  await expect(cards.first()).toBeVisible();
  const n = await cards.count();
  expect(n).toBeGreaterThan(0);

  // карточка: заголовок, эффект, срок, кнопки; «почему» с источниками
  const first = cards.first();
  await expect(first.getByTestId("action-effect").first()).not.toBeEmpty();
  await expect(first.getByText(/Срок:/).first()).toBeVisible();
  for (const name of ["Сделано", "Отложить", "Не актуально", "Почему?"]) await expect(first.getByRole("button", { name }).first()).toBeVisible();
  await first.getByRole("button", { name: "Почему?" }).first().click();
  await expect(first.getByTestId("why").first()).toContainText("·");
  await first.getByRole("button", { name: /Скрыть/ }).first().click();

  // группы по срочности и фильтр по категории
  await expect(page.locator("[data-testid^='group-']").first()).toBeVisible();
  const catGroup = page.getByRole("group", { name: "Категория" });
  await expect(catGroup.getByRole("button", { name: "Все" })).toBeVisible();
  await page.screenshot({ path: "e2e/screenshots/plan-list.png", fullPage: false });

  // «Сделано» -> карточка уходит из плана, появляется в истории
  const title = (await first.locator("h3").first().innerText()).trim();
  const rule = await first.getAttribute("data-rule");
  await first.getByRole("button", { name: "Сделано" }).first().click();
  await expect(page.locator(`[data-testid='action-card'][data-rule='${rule}']`)).toHaveCount(0);
  await page.getByRole("tab", { name: "История" }).click();
  const hist = page.getByTestId("history-card");
  await expect(hist.filter({ hasText: title })).toHaveCount(1);
  await expect(hist.first().getByText("Сделано", { exact: true })).toBeVisible();
  await page.screenshot({ path: "e2e/screenshots/plan-history.png" });
  // вернуть в план
  await hist.filter({ hasText: title }).getByRole("button", { name: "Вернуть в план" }).click();
  await expect(hist.filter({ hasText: title })).toHaveCount(0);
  await page.getByRole("tab", { name: "План" }).click();
  await expect(page.locator(`[data-testid='action-card'][data-rule='${rule}']`)).toHaveCount(1);

  // «Не актуально» требует причину
  const card2 = cards.first();
  await card2.getByRole("button", { name: "Не актуально" }).first().click();
  await expect(card2.getByRole("button", { name: "Отправить" }).first()).toBeDisabled();
  await card2.getByPlaceholder(/Например/).first().fill("не наш случай");
  await card2.getByRole("button", { name: "Отправить" }).first().click();
  await page.getByRole("tab", { name: "История" }).click();
  await expect(page.getByTestId("history-card").filter({ hasText: "не наш случай" })).toHaveCount(1);

  // альтернативы: у группы-альтернатив есть раскрывающийся блок, итог плана подписан как оценка
  await page.getByRole("tab", { name: "План" }).click();
  await expect(page.getByTestId("plan-total")).toContainText("альтернативы");
  const alts = page.getByTestId("alternatives");
  if ((await alts.count()) > 0) {
    await alts.first().locator("summary").click();
    await expect(alts.first().getByTestId("alt-card").first()).toBeVisible();
  }

  // «Пульс»: блок «Приоритетные направления недели»
  await page.goto("/app");
  await expect(page.getByRole("heading", { name: "Приоритетные направления недели" })).toBeVisible();
  expect(await page.getByTestId("pulse-action").count()).toBeLessThanOrEqual(3);
});

test("аргументы для повышения цены: окно, текст с цифрами, копирование (демо-бизнес)", async ({ page, context }) => {
  test.setTimeout(240_000);
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/register");
  await page.getByLabel("Почта").fill(`plan2-${Date.now()}@example.com`);
  await page.getByLabel("Пароль").fill(password);
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Создать аккаунт" }).click();
  await expect(page).toHaveURL(/\/app$/);
  const demo = await page.evaluate(async () => {
    const r = await fetch("/api/demo", { method: "POST", headers: { "X-Requested-With": "civion", Accept: "application/json" } });
    const j = await r.json();
    localStorage.setItem("civion-business", String(j.id));
    return j;
  });
  expect(demo.is_demo).toBeTruthy();
  await expect(async () => {
    const r = await page.request.get(`/api/businesses/${demo.id}/actions`);
    expect(((await r.json()).items ?? []).length).toBeGreaterThan(3);
  }).toPass({ timeout: 180_000, intervals: [3000] });

  await page.goto("/app/plan");
  await expect(page.getByTestId("action-card").first()).toBeVisible();
  await expect(page.getByText(/Это демо/).first()).toBeVisible();
  await expect(page.getByRole("button", { name: "Сделано" })).toHaveCount(0);        // демо менять нельзя

  await page.getByRole("button", { name: "Аргументы для повышения цены" }).first().click();
  const modal = page.getByTestId("pricing-modal");
  await expect(modal).toBeVisible();
  const text = modal.getByTestId("pricing-text");
  await expect(text).toContainText("%");
  await expect(text).toContainText("затраты");
  await page.screenshot({ path: "e2e/screenshots/plan-pricing.png" });
  const shown = (await text.innerText()).trim();
  await modal.getByRole("button", { name: "Скопировать текст" }).click();
  await expect(modal.getByTestId("copied")).toBeVisible();
  const clip = await page.evaluate(() => navigator.clipboard.readText());
  expect(clip.replace(/\s+/g, " ").trim()).toBe(shown.replace(/\s+/g, " ").trim());
  // вариант для B2B
  await modal.getByRole("button", { name: "Партнёрам (B2B)" }).click();
  await expect(text).toContainText("Коллеги");
  await page.keyboard.press("Escape");
  await expect(modal).toHaveCount(0);
});
