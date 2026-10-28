import { describe, expect, it } from "vitest";
import { metricHelp, metricLabel, reasonLabel } from "../src/labels";

const observationReasons = [
  "measurement_window_unavailable",
  "prefix_cache_not_configured",
  "prefix_cache_endpoint_missing",
  "prefix_cache_metrics_http_failed",
  "prefix_cache_parse_failed",
  "prefix_cache_baseline_missing",
  "prefix_cache_window_sample_missing",
  "prefix_cache_legacy_block_counters",
  "prefix_cache_series_mismatch",
  "prefix_cache_counter_reset",
  "prefix_cache_hits_without_queries",
  "prefix_cache_counters_missing",
  "prefix_cache_observation_failed",
  "prefix_cache_zero_queries",
  "prefix_cache_overall_window_only",
] as const;

describe("prefix-cache observation reasons", () => {
  it("resolves measurement_window_unavailable to Chinese copy", () => {
    expect(reasonLabel("measurement_window_unavailable")).toBe(
      "没有可用的测量窗口",
    );
  });

  it.each(observationReasons)(
    "resolves %s instead of echoing the raw key",
    (key) => {
      const label = reasonLabel(key);
      expect(label).not.toBe(key);
      expect(label).toMatch(/[\u4e00-\u9fff]/);
    },
  );

  it("labels serving-goodput metrics and population reasons", () => {
    for (const key of [
      "request_goodput",
      "output_token_goodput",
      "slo_attainment",
      "slo_conforming",
      "slo_determined",
      "slo_attainment_ttft",
      "slo_conforming_ttft",
      "slo_determined_ttft",
      "slo_attainment_tpot",
      "slo_conforming_tpot",
      "slo_determined_tpot",
      "slo_attainment_e2el",
      "slo_conforming_e2el",
      "slo_determined_e2el",
      "goodput_slo_ttft_ms",
      "goodput_slo_tpot_ms",
      "goodput_slo_e2el_ms",
    ]) {
      expect(metricLabel(key)).not.toBe(key);
      expect(metricLabel(key)).toMatch(/[\u4e00-\u9fff]/);
    }
    expect(reasonLabel("non_positive_duration")).not.toBe(
      "non_positive_duration",
    );
    expect(reasonLabel("no_determined_requests")).not.toBe(
      "no_determined_requests",
    );
    expect(reasonLabel("usage_not_reported")).toBe("服务未返回 token 用量");
    expect(metricHelp("output_token_goodput")).toContain("completion");
  });

  it("keeps the three vLLM prefix-cache labels distinct from usage token cache", () => {
    expect(metricLabel("prefix_cache_query_tokens")).toBe(
      "vLLM 前缀缓存查询 token 数",
    );
    expect(metricLabel("prefix_cache_hit_tokens")).toBe(
      "vLLM 前缀缓存命中 token 数",
    );
    expect(metricLabel("prefix_cache_hit_rate")).toBe("vLLM 前缀缓存命中率");
    expect(metricHelp("prefix_cache_query_tokens")).toContain(
      "vllm_prometheus",
    );
    expect(metricHelp("prefix_cache_hit_rate")).toContain("不记成 0");
    expect(metricLabel("prefix_cache_hit_rate")).not.toBe(
      metricLabel("token_cache_token_hit_rate"),
    );
  });
});
