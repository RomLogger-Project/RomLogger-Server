import { defineConfig, devices } from '@playwright/test'

// E2E runs against an already running Web Console (container or uvicorn) with the
// synthetic DB: E2E_BASE_URL=http://127.0.0.1:8091 npx playwright test --trace off
const exe = process.env.PW_CHROMIUM_PATH
export default defineConfig({
  testDir: 'e2e',
  timeout: 60_000,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: process.env.E2E_BASE_URL ?? 'http://127.0.0.1:8091',
    trace: 'off',
    launchOptions: exe ? { executablePath: exe } : {},
    locale: 'ja-JP',
    timezoneId: 'UTC', // browser TZ differs from display TZ on purpose
  },
  projects: [
    { name: 'pc', use: { viewport: { width: 1366, height: 900 } } },
    { name: 'mobile', use: { ...devices['Pixel 7'], defaultBrowserType: 'chromium' } },
  ],
})
