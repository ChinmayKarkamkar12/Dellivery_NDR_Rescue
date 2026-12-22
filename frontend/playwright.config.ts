import { defineConfig, devices } from "@playwright/test";

/** The chat in real browsers, against the real app on the fake TMS (never the real one).
 * Playwright starts the fake TMS, the app on a fresh database, and the built frontend. */
const root = "..";
const app = "http://127.0.0.1:8100";

export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: { baseURL: "http://127.0.0.1:4173", trace: "retain-on-failure" },
  projects: [
    { name: "mobile-chrome", use: { ...devices["Pixel 7"] } },
    // Safari's engine; run locally with --project mobile-safari (CI installs Chromium only).
    { name: "mobile-safari", use: { ...devices["iPhone 15"] } },
  ],
  webServer: [
    {
      command: "uv run python -m tests.e2e_stack fake-tms --port 9100",
      cwd: root,
      env: { PYTHONPATH: "backend" },
      url: "http://127.0.0.1:9100/docs",
      reuseExistingServer: !process.env.CI,
    },
    {
      command: "uv run python -m tests.e2e_stack app --port 8100 --tms http://127.0.0.1:9100",
      cwd: root,
      env: { PYTHONPATH: "backend" },
      url: `${app}/healthz`,
      timeout: 120_000,
      reuseExistingServer: !process.env.CI,
    },
    {
      command: "pnpm serve:built",
      env: { API_PROXY_TARGET: app },
      url: "http://127.0.0.1:4173",
      timeout: 120_000,
      reuseExistingServer: !process.env.CI,
    },
  ],
});
