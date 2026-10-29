import { defineConfig } from "@playwright/test";
import config from "./playwright.config";

// These functional checks use freshly generated result facts. Large frozen-data
// and external-service checks remain in the explicit frozen-data configuration.
export default defineConfig({
  ...config,
  grep: /Operation review|Platform recovery|Platform workspace|Platform dashboard|Design upgrade|terminal Desk defaults|mobile scene and selected|scene controls stay|Trace request pages retain|results workspace compares|manual time drafts|terminal manual refresh|subpath deployment|resource monitoring preserves|Trace stages|Requests inline/,
  webServer: {
    command:
      "../.venv/bin/python -m benchmarks.workbench_server --browser-fixture --port 8089",
    cwd: ".",
    url: "http://127.0.0.1:8089/health",
    reuseExistingServer: false,
    timeout: 30_000,
  },
  use: { ...config.use, baseURL: "http://127.0.0.1:8089" },
});
