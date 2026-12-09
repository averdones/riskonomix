import { defineConfig } from "@playwright/test";
import { existsSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
const dataDirectory = mkdtempSync(join(tmpdir(), "riskonomix-browser-tests-"));
export default defineConfig({
  testDir: "./e2e",
  workers: 1,
  timeout: 120_000,
  use: {
    channel:
      process.env.RISKONOMIX_BROWSER_CHANNEL ??
      (existsSync("/Applications/Google Chrome.app") ? "chrome" : undefined),
    baseURL: "http://127.0.0.1:8010",
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
  },
  webServer: {
    command: `uv run --directory .. --locked riskonomix serve --data "${dataDirectory}" --port 8010`,
    url: "http://127.0.0.1:8010/api/health",
    reuseExistingServer: false,
  },
});
