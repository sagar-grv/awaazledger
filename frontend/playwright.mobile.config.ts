import { defineConfig } from '@playwright/test'
import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const runDir = mkdtempSync(join(tmpdir(), 'awaaz-mobile-e2e-'))
const chromium = process.env.AWAAZ_TEST_CHROMIUM
const consumerCode = 'mobile-playwright-synthetic-consumer-only'
const merchantCode = 'mobile-playwright-synthetic-merchant-only'

export default defineConfig({
  testDir: './tests/mobile',
  workers: 1,
  timeout: 35_000,
  use: {
    baseURL: 'http://127.0.0.1:5173',
    browserName: 'chromium',
    isMobile: true,
    hasTouch: true,
    trace: 'retain-on-failure',
    launchOptions: chromium ? { executablePath: chromium } : {},
  },
  projects: [
    { name: 'Android compact', use: { viewport: { width: 360, height: 800 } } },
    { name: 'Android large', use: { viewport: { width: 412, height: 915 } } },
  ],
  webServer: [
    {
      command: process.platform === 'win32'
        ? '"%AWAAZ_SANDBOX_PYTHON%" ../scripts/run_mobile_backend.py'
        : '"$AWAAZ_SANDBOX_PYTHON" ../scripts/run_mobile_backend.py',
      url: 'http://127.0.0.1:8011/api/v1/sandbox/health',
      env: {
        AWAAZ_SANDBOX_PYTHON: process.env.AWAAZ_SANDBOX_PYTHON || 'python',
        AWAAZ_SANDBOX_WEB_DIR: '',
        AWAAZ_SANDBOX_OFFLINE: '1',
        AWAAZ_SANDBOX_DB: join(runDir, 'test.sqlite3'),
        AWAAZ_SANDBOX_CONSUMER_CODE: consumerCode,
        AWAAZ_SANDBOX_MERCHANT_CODE: merchantCode,
        AWAAZ_SANDBOX_TLS_CERT: '',
        AWAAZ_SANDBOX_TLS_KEY: '',
      },
    },
    { command: 'npm run dev:mobile', url: 'http://127.0.0.1:5173' },
    {
      command: 'npm run dev -- --host 127.0.0.1 --port 5174 --strictPort',
      url: 'http://127.0.0.1:5174',
      env: { VITE_API_BASE_URL: 'http://127.0.0.1:18000/api/v1' },
    },
  ],
})
