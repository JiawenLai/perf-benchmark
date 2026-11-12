import { useSyncExternalStore } from "react";
export const SCENE_METRICS = [
  "ttft",
  "tpot",
  "itl",
  "e2e",
  "input_tokens",
  "output_tokens",
  "workload_prompt",
  "workload_completion",
  "workload_total",
  "prefill_throughput",
  "decode_throughput",
  "actual_in_flight_concurrency",
  "pre_output_concurrency",
  "output_concurrency",
  "offered_rps",
  "admitted_rps",
  "completed_rps",
  "output_tokens_per_event_estimate",
  "speculative_acceptance_proxy",
];
export const RESULT_METRICS = [
  "workload_rps",
  "workload_prompt",
  "workload_completion",
  "ttft",
  "tpot",
  "itl",
  "e2e",
  "input_tokens",
  "output_tokens",
  "succeeded",
  "failed",
  "cancelled",
  "actual_in_flight_concurrency",
  "request_pending_depth",
  "token_cache_token_hit_rate",
  "token_cache_observation_rate",
  "prefix_cache_hit_rate",
  "speculative_acceptance_proxy",
];
export const CHARTS = {
  scene: { load: "负载过程", metrics: "指标曲线", details: "负载明细" },
  results: {
    requests: "请求吞吐",
    tokens: "Token 吞吐",
    tradeoff: "吞吐与延迟",
    latency: "请求延迟",
    tokenCounts: "每请求 Token",
    outcomes: "请求结果",
    occupancy: "并发与等待队列",
    cache: "Token 缓存",
    proxy: "推测解码 · 代理估算",
  },
};
export const STATISTICS = [
  "am",
  "hm",
  "p50",
  "p90",
  "p95",
  "p99",
  "min",
  "max",
];
export type DisplayView = "scene" | "results";
export type DisplayPreference = {
  rows: number;
  columns: number;
  charts: string[];
  metrics: string[];
  statistics: string[];
};
export type DisplayPreferences = Record<DisplayView, DisplayPreference>;
export const DEFAULT_DISPLAY: DisplayPreferences = {
  scene: {
    rows: 3,
    columns: 2,
    charts: Object.keys(CHARTS.scene),
    metrics: [
      "ttft",
      "workload_completion",
      "actual_in_flight_concurrency",
      "tpot",
      "itl",
      "e2e",
    ],
    statistics: ["am", "p99"],
  },
  results: {
    rows: 4,
    columns: 3,
    charts: Object.keys(CHARTS.results),
    metrics: RESULT_METRICS,
    statistics: ["am", "p90", "p99"],
  },
};
const KEY = "perf-benchmark.display.v1";
function read() {
  try {
    return localStorage.getItem(KEY);
  } catch {
    return null;
  }
}
function subscribe(callback: () => void) {
  window.addEventListener("storage", callback);
  window.addEventListener("display-preferences", callback);
  return () => {
    window.removeEventListener("storage", callback);
    window.removeEventListener("display-preferences", callback);
  };
}
export function parseDisplay(raw: string | null): DisplayPreferences {
  try {
    const value = JSON.parse(raw || "null");
    if (!value) return DEFAULT_DISPLAY;
    const result = {} as DisplayPreferences;
    for (const view of ["scene", "results"] as const) {
      const item = value[view],
        base = DEFAULT_DISPLAY[view];
      const selection = (key: string, allowed: string[], fallback: string[]) =>
        Array.isArray(item?.[key])
          ? [
              ...new Set<string>(
                item[key].filter(
                  (v: unknown) => typeof v === "string" && allowed.includes(v),
                ),
              ),
            ]
          : fallback;
      result[view] = {
        rows:
          Number.isInteger(item?.rows) && item.rows >= 1 && item.rows <= 6
            ? item.rows
            : base.rows,
        columns: [1, 2, 3].includes(item?.columns)
          ? item.columns
          : base.columns,
        charts: selection("charts", Object.keys(CHARTS[view]), base.charts),
        metrics: selection(
          "metrics",
          view === "scene" ? SCENE_METRICS : RESULT_METRICS,
          base.metrics,
        ),
        statistics: selection("statistics", STATISTICS, base.statistics),
      };
      if (!result[view].statistics.length)
        result[view].statistics = base.statistics;
    }
    return result;
  } catch {
    return DEFAULT_DISPLAY;
  }
}
export function saveDisplay(value: DisplayPreferences) {
  localStorage.setItem(
    KEY,
    JSON.stringify(parseDisplay(JSON.stringify(value))),
  );
  window.dispatchEvent(new Event("display-preferences"));
}
export function useDisplayPreferences() {
  const raw = useSyncExternalStore(subscribe, read, () => null);
  return { preferences: parseDisplay(raw), customized: raw !== null };
}
