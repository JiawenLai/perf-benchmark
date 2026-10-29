import { defineConfig } from "@playwright/test";
import config from "./playwright.config";

export default defineConfig({
  ...config,
  testMatch: "mock-demo.spec.ts",
  testIgnore: [],
  outputDir: "test-results-demo",
  timeout: 90_000,
  webServer: {
    command: "../.venv/bin/python -m benchmarks.workbench_demo --port 8098",
    cwd: ".",
    url: "http://127.0.0.1:8098/health",
    reuseExistingServer: false,
    timeout: 60_000,
  },
  use: {
    ...config.use,
    baseURL: "http://127.0.0.1:8098",
    actionTimeout: 10_000,
  },
});
