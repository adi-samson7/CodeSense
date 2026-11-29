import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end tests run against a live CodeSense stack (backend + frontend dev server).
 * Start both first (see README), then: CODESENSE_E2E_URL=http://localhost:5173 npm run test:e2e
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 120_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: process.env.CODESENSE_E2E_URL ?? "http://localhost:5173",
    viewport: { width: 1440, height: 900 },
    colorScheme: "dark",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } }],
});
