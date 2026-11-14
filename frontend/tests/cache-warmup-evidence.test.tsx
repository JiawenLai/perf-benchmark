import { afterEach, expect, it } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import { CacheWarmupEvidence } from "../src/PrefixCacheEvidence";

afterEach(cleanup);

it("distinguishes partial preparation usage and destination delivery from actual replicas", () => {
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
              source: "first_turns",
              status: "completed",
              target_scope: "initial_cycle_0",
              selected_sessions: 2,
              input_count: 2,
              planned_requests: 8,
              attempted_requests: 8,
              succeeded_requests: 8,
              repeats: 2,
              concurrency: 2,
              request_limit: 100,
              routing_mode: "explicit_destinations",
              output_policy: "preserve",
              duration_ms: 60,
              formal_start_delay_ms: 12,
              usage: {
                input_tokens: 80,
                output_tokens: null,
                input_observed_requests: 4,
                output_observed_requests: 0,
              },
              destinations: [
                {
                  name: "worker-a",
                  replica: "rank-0",
                  planned_requests: 4,
                  attempted_requests: 4,
                  succeeded_requests: 4,
                  covered_inputs: 2,
                },
              ],
            },
          },
        },
      ]}
    />,
  );
  const evidence = screen.getByRole("region", { name: "缓存预热" });
  expect(evidence).toHaveTextContent("指定推理目的地");
  expect(evidence).toHaveTextContent("重复 2 · 并发 2 · 总请求上限 100");
  expect(evidence).toHaveTextContent("保留原输出预算");
  expect(evidence).toHaveTextContent("准备总耗时 100.000 ms");
  expect(evidence).toHaveTextContent("到正式启动间隔 12.000 ms");
  expect(evidence).toHaveTextContent("服务预热输入 0 token（完整，1/1 请求）");
  expect(evidence).toHaveTextContent("缓存预热输入 80 token（部分，4/8 请求）");
  expect(evidence).toHaveTextContent("缓存预热输出 未知（0/8 请求）");
  expect(evidence).toHaveTextContent("实际副本和缓存驻留仍未验证");
  const table = within(evidence).getByRole("table", {
    name: "轮次 t 预热目的地发送覆盖",
  });
  expect(
    within(table).getByRole("row", { name: /worker-a/ }),
  ).toHaveTextContent("rank-0");
  expect(
    within(table).getByRole("row", { name: /worker-a/ }),
  ).toHaveTextContent("2/2");
});
