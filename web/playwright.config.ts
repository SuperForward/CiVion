import { defineConfig } from "@playwright/test";

/** E2E идёт против запущенных `next start` и `python -m api`.
 *  Адрес сайта – E2E_BASE_URL (по умолчанию http://127.0.0.1:3010). Браузер: установленный Edge/Chrome (E2E_CHANNEL), без загрузки Chromium. */
export default defineConfig({
  testDir: "./e2e",
  outputDir: "./test-results",
  reporter: [["list"], ["html", { open: "never", outputFolder: "playwright-report" }]],
  timeout: 90_000,
  expect: { timeout: 20_000 },
  retries: 0,
  workers: 1,
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://127.0.0.1:3010",
    channel: process.env.E2E_CHANNEL ?? "msedge",
    trace: "retain-on-failure",
    // тур по приложению при первом входе отключён для старых сценариев (его проверяет tour.spec.ts)
    storageState: {
      cookies: [],
      origins: [{ origin: new URL(process.env.E2E_BASE_URL ?? "http://127.0.0.1:3010").origin, localStorage: [{ name: "civion-tour-skip", value: "1" }] }],
    },
    locale: "ru-RU",
    colorScheme: "dark",
    launchOptions: { args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"] },
  },
});
