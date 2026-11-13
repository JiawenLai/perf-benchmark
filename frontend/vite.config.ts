import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

const backend = { target: "http://127.0.0.1:8088", changeOrigin: false };

export default defineConfig({
  base: "./",
  plugins: [react(), tailwindcss()],
  build: { outDir: "../perf_benchmark/app/workbench", emptyOutDir: true },
  server: {
    proxy: { "/api": backend, "/benchmarks": backend },
  },
  test: { environment: "jsdom", include: ["tests/**/*.test.{ts,tsx}"] },
});
