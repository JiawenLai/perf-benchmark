import { afterEach, expect, it } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { CacheWarmupEvidence } from "../src/PrefixCacheEvidence";

afterEach(cleanup);

it.each([
  { source: "first_turns", output_policy: "preserve", max_output_tokens: null, label: "保留原输出预算" },
  { source: "dataset", output_policy: "limited", max_output_tokens: 1, label: "输出上限 1 token" },
])("shows single-ingress delivery and usage without claiming rank coverage ($source)", ({ source, output_policy, max_output_tokens, label }) => {
  render(
    <CacheWarmupEvidence
      scopeLabels={{ t: "轮次 1" }}
      trials={[
        {
          trial_id: "t",
          preparation: {
            duration_ms: 100,
            planning_duration_ms: 5,
            service_duration_ms: 20,
            cleanup_duration_ms: 3,
            attempted_requests: 1,
            service_usage: {
              input_tokens: 0,
              output_tokens: 0,
              input_observed_requests: 1,
              output_observed_requests: 1,
            },
            cache_warmup: {
              source,
              status: "completed",
              target_scope: "initial_cycle_0",
              selected_sessions: 2,
              input_count: 2,
              planned_requests: 8,
              attempted_requests: 8,
              succeeded_requests: 8,
              repeats: 4,
              concurrency: 2,
              request_limit: 100,
              covered_inputs: 2,
              output_policy,
              max_output_tokens,
              duration_ms: 60,
              formal_start_delay_ms: 12,
              usage: {
                input_tokens: 80,
                output_tokens: null,
                input_observed_requests: 4,
                output_observed_requests: 0,
              },
            },
          },
        },
      ]}
    />,
  );
  const evidence = screen.getByRole("region", { name: "缓存预热" });
  expect(evidence).toHaveTextContent("共享推理入口");
  expect(evidence).toHaveTextContent("重复 4 · 并发 2 · 总请求上限 100");
  expect(evidence).toHaveTextContent(label);
  expect(evidence).toHaveTextContent("准备总耗时 100.000 ms");
  expect(evidence).toHaveTextContent("到正式启动间隔 12.000 ms");
  expect(evidence).toHaveTextContent("服务预热输入 0 token（完整，1/1 请求）");
  expect(evidence).toHaveTextContent("缓存预热输入 80 token（部分，4/8 请求）");
  expect(evidence).toHaveTextContent("缓存预热输出 未知（0/8 请求）");
  expect(evidence).toHaveTextContent("输入送达 2 / 2");
  expect(evidence).toHaveTextContent("实际 rank 覆盖和缓存驻留仍未验证");
  expect(evidence).not.toHaveTextContent("声明副本");
});
