import { defineConfig } from "vitest/config";
import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import type { Plugin } from "vite";

const backend = { target: "http://127.0.0.1:8088", changeOrigin: false };
const frontendPath = (path: string) =>
  fileURLToPath(new URL(path, import.meta.url));
const rawFiles = [
  "../README.md",
  "../perf_benchmark/plugins/saver/sqlite/schema.py",
];

const docsEntry: Plugin = {
  name: "local-docs-entry",
  configureServer(server) {
    server.middlewares.use((request, _response, next) => {
      if (request.url === "/docs" || request.url?.startsWith("/docs?")) {
        request.url = "/docs.html" + request.url.slice("/docs".length);
      }
      next();
    });
  },
};

export default defineConfig({
  base: "./",
  plugins: [docsEntry, react(), tailwindcss()],
  build: {
    outDir: "../perf_benchmark/app/workbench",
    emptyOutDir: true,
    rolldownOptions: {
      input: [frontendPath("./index.html"), frontendPath("./docs.html")],
    },
  },
  server: {
    fs: {
      allow: [
        ".",
        "../docs",
        "../examples",
        "../perf_benchmark/app/result_labels.json",
        "../perf_benchmark/app/credential_patterns.json",
        "../perf_benchmark/app/scenario_templates",
      ]
        .map(frontendPath)
        .concat(
          // Vite checks both the file path and the raw module ID.
          rawFiles.map(frontendPath).flatMap((path) => [path, `${path}?raw`]),
        ),
    },
    proxy: { "/api": backend, "/benchmarks": backend },
  },
  test: { environment: "jsdom", include: ["tests/**/*.test.{ts,tsx}"] },
});
