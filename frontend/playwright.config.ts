import { defineConfig, devices } from "@playwright/test";

// Smoke tests against the static export + a running API (NEXT_PUBLIC_API_URL baked at build time).
// - default: serves ./out on E2E_PORT (the API must allow that origin in ONTELYS_CORS_ORIGINS)
// - E2E_BASE_URL=http://localhost:3078: test an already running stack (e.g. docker compose)
const PORT = Number(process.env.E2E_PORT ?? 4173);
const external = process.env.E2E_BASE_URL;

export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: { baseURL: external ?? `http://localhost:${PORT}`, trace: "retain-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } }],
  webServer: external
    ? undefined
    : {
        command: `node scripts/serve-static.mjs out ${PORT}`,
        url: `http://localhost:${PORT}/`,
        reuseExistingServer: !process.env.CI,
      },
});
