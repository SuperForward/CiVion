import { expect, test } from "@playwright/test";

/** Скриншоты для ревью: e2e/screenshots/ (в git не попадает). */
const OUT = "e2e/screenshots";
const email = `shots-${Date.now()}@example.com`;

test("скриншоты страниц", async ({ page }) => {
  test.setTimeout(180_000);
  // лендинг, десктоп
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  await page.waitForTimeout(3500); // WebGL-сцена подгружается после load
  await page.screenshot({ path: `${OUT}/landing-desktop-hero.png` });
  await page.evaluate(() => document.getElementById("solutions")?.scrollIntoView());
  await page.waitForTimeout(1800);
  await page.screenshot({ path: `${OUT}/landing-desktop-solutions.png` });
  await page.evaluate(() => document.getElementById("start")?.scrollIntoView());
  await page.waitForTimeout(2500);
  await page.screenshot({ path: `${OUT}/landing-desktop-final.png` });

  // лендинг, телефон
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto("/");
  await page.waitForTimeout(3500);
  await page.screenshot({ path: `${OUT}/landing-mobile-hero.png` });
  await page.evaluate(() => document.getElementById("solutions")?.scrollIntoView());
  await page.waitForTimeout(1800);
  await page.screenshot({ path: `${OUT}/landing-mobile-solutions.png` });

  // вход
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/login");
  await page.screenshot({ path: `${OUT}/login.png` });

  // регистрация → приложение
  await page.goto("/register");
  await page.getByLabel("Почта").fill(email);
  await page.getByLabel("Пароль").fill("shots-password-123");
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Создать аккаунт" }).click();
  await expect(page).toHaveURL(/\/app$/);
  await page.screenshot({ path: `${OUT}/app-pulse-placeholder.png` });

  await page.goto("/app/market");
  await expect(page.getByTestId("target-cpi_yoy_ru")).toContainText("6,35");
  await page.waitForTimeout(600);
  await page.screenshot({ path: `${OUT}/market-list.png`, fullPage: true });

  await page.goto("/app/market/cpi_yoy_ru");
  await expect(page.getByTestId("forecast-chart").locator("canvas").first()).toBeVisible();
  await page.waitForTimeout(800);
  await page.screenshot({ path: `${OUT}/market-detail-dark.png`, fullPage: true });

  await page.getByTestId("theme-toggle").click();
  await page.waitForTimeout(800);
  await page.screenshot({ path: `${OUT}/market-detail-light.png`, fullPage: true });

  await page.goto("/app/market/usd");
  await expect(page.getByTestId("forecast-chart").locator("canvas").first()).toBeVisible();
  await page.waitForTimeout(800);
  await page.screenshot({ path: `${OUT}/market-scenarios-light.png`, fullPage: true });

  // мобильное приложение
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto("/app/market/cpi_yoy_ru");
  await expect(page.getByTestId("forecast-chart").locator("canvas").first()).toBeVisible();
  await page.waitForTimeout(800);
  await page.screenshot({ path: `${OUT}/market-detail-mobile.png` });
});
