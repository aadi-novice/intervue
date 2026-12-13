import { defineConfig, devices } from "@playwright/test";

// Golden-path e2e against a running stack. Locally:
//   docker compose -p intervue-e2e -f docker-compose.yml -f docker-compose.e2e.yml up -d --build
//   E2E_BASE_URL=http://localhost:3001 npx playwright test
export default defineConfig({
  testDir: "./e2e",
  timeout: 240_000,
  expect: { timeout: 20_000 },
  fullyParallel: false,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3000",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    // Check the settled page: axe scanning mid-fade reports false contrast failures.
    contextOptions: { reducedMotion: "reduce" },
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
