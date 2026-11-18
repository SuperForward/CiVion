import { expect, test } from "@playwright/test";

const email = `events-${Date.now()}@example.com`;
const password = "e2e-password-123";

test("события: лента демо-бизнеса, фильтры, карточка с влиянием, «Пульс»", async ({ page }) => {
  test.setTimeout(180_000);
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/register");
  await page.getByLabel("Почта").fill(email);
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

  await page.goto("/app/events");
  await expect(page.getByRole("heading", { level: 1, name: "События" })).toBeVisible();
  const cards = page.getByTestId("event-card");
  await expect(cards.first()).toBeVisible();
  const total = await cards.count();
  expect(total).toBeGreaterThan(3);

  // карточка: заголовок-ссылка на оригинал, вид, знак, источник, блок «Что это значит для вас»
  const first = cards.first();
  await expect(first.locator("h3 a[href^='http']")).toBeVisible();
  await expect(first.getByText("Что это значит для вас")).toBeVisible();
  await expect(first.getByTestId("event-impact")).not.toBeEmpty();
  await expect(first.getByText(/Источник:/)).toBeVisible();
  await expect(first.getByRole("img", { name: /сила \d из 3/ })).toBeVisible();

  // оценка в рублях хотя бы у одной карточки (инфляция, ставка, курс, топливо)
  await expect(page.getByTestId("event-impact").filter({ hasText: "₽" }).first()).toBeVisible();

  // фильтр по виду
  const kindChips = page.getByRole("group", { name: "Вид события" }).getByRole("button");
  const nChips = await kindChips.count();
  expect(nChips).toBeGreaterThan(2);
  const chip = kindChips.nth(1);
  const kindName = (await chip.innerText()).split("·")[0].trim();
  await chip.click();
  await expect(chip).toHaveAttribute("aria-pressed", "true");
  await expect(async () => {
    const kinds = await cards.evaluateAll((els) => els.map((e) => e.getAttribute("data-kind")));
    expect(kinds.length).toBeGreaterThan(0);
    expect(new Set(kinds).size).toBe(1);
  }).toPass();
  await expect(cards.first().getByText(kindName, { exact: false }).first()).toBeVisible();
  await page.getByRole("group", { name: "Вид события" }).getByRole("button", { name: "Все" }).click();

  // поиск по заголовкам: число найденных берём из строки «Найдено: N», а не из числа карточек (список перерисовывается)
  const totalOf = async () => Number(((await page.getByTestId("events-total").innerText()).match(/Найдено: (\d+)/) ?? [])[1] ?? NaN);
  await expect(async () => expect(await totalOf()).toBeGreaterThan(3)).toPass();
  const before = await totalOf();
  await page.getByLabel("Поиск по заголовкам").fill("налог");
  await expect(async () => {
    const n = await totalOf();
    expect(n).toBeGreaterThan(0);
    expect(n).toBeLessThan(before);
    const titles = await cards.locator("h3").allInnerTexts();
    expect(titles.length).toBeGreaterThan(0);
    expect(titles.every((t) => /налог/i.test(t))).toBeTruthy();
  }).toPass();
  await page.getByLabel("Поиск по заголовкам").fill("zzzz-нет-такого");
  await expect(page.getByText("Событий не найдено")).toBeVisible();
  await page.getByRole("button", { name: "Сбросить фильтры" }).click();
  await expect(cards.first()).toBeVisible();

  // фильтр по региону
  const regionSelect = page.getByLabel("Регион");
  const opts = await regionSelect.locator("option").allInnerTexts();
  expect(opts.length).toBeGreaterThanOrEqual(2);                      // «Все регионы» и «Вся страна» (региональные события чужих регионов бизнесу не показываются)
  await regionSelect.selectOption({ label: opts.find((o) => o.startsWith("Вся страна")) ?? opts[1] });
  await expect(async () => {
    const regionChips = await cards.locator("[title='регион события']").count();
    expect(regionChips).toBe(0);                                      // у общероссийских событий региона нет
    expect(await cards.count()).toBeGreaterThan(0);
  }).toPass();
  await regionSelect.selectOption({ index: 0 });

  // сортировка по значимости и подгрузка страницы
  await page.getByRole("button", { name: "по значимости" }).click();
  await expect(cards.first()).toBeVisible();
  const more = page.getByRole("button", { name: "Показать ещё" });
  if (await more.isVisible()) {
    const n0 = await cards.count();
    await more.click();
    await expect(async () => expect(await cards.count()).toBeGreaterThan(n0)).toPass();
  }
  await page.screenshot({ path: "e2e/screenshots/events-feed.png", fullPage: false });

  // «Пульс»: три события недели
  await page.goto("/app");
  const pulse = page.getByTestId("pulse-events");
  await expect(pulse).toBeVisible();
  expect(await pulse.getByTestId("event-card").count()).toBeLessThanOrEqual(3);
  expect(await pulse.getByTestId("event-card").count()).toBeGreaterThan(0);
  await page.screenshot({ path: "e2e/screenshots/events-pulse.png", fullPage: false });
});
