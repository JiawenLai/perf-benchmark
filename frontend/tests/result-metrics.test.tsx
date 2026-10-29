import { afterEach, describe, expect, it } from "vitest";
import "@testing-library/jest-dom/vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { Table } from "../src/components";
import ResultMetrics, { RESULT_METRIC_GROUPS } from "../src/ResultMetrics";
import type { Row } from "../src/api";

afterEach(cleanup);

function metric(
  name: string,
  statistic: string,
  value: unknown,
  extra: Row = {},
): Row {
  return {
    metric: name,
    statistic,
    value,
    unit: "ms",
    availability: "available",
    scope: "trial",
    scope_id: "trial-1",
    name: "raw-trial-name",
    state: "final",
    source: "protocol_output_event",
    formula_version: "standard-window-v8",
    ...extra,
  };
}

function show(
  rows: Row[],
  group = "latency",
  extra: Partial<Parameters<typeof ResultMetrics>[0]> = {},
) {
  return render(
    <ResultMetrics
      rows={rows}
      group={group}
      scopeLabels={{ "trial-1": "轮次 1", "trial-2": "轮次 2" }}
      {...extra}
    />,
  );
}

describe("result metric matrices", () => {
  it("transposes metrics into columns, converts seconds only for display and preserves observed zero", () => {
    show([
      metric("ttft", "am", 0.025, { unit: "s" }),
      metric("ttft", "p90", 0.04, { unit: "s" }),
      metric("tpot", "am", 0),
      metric("tpot", "p90", 12.3),
    ]);
    const table = screen.getByRole("table", { name: "请求延迟 · 分布" });
    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((cell) => cell.textContent),
    ).toEqual(["统计值", "TTFT(ms)", "TPOT(ms)"]);
    expect(
      within(table)
        .getAllByRole("rowheader")
        .map((cell) => cell.textContent),
    ).toEqual(["Mean", "P90"]);
    expect(
      within(table).getByRole("button", {
        name: "TTFT · Mean：25 ms，查看数据说明",
      }).textContent,
    ).toBe("25");
    expect(
      within(table).getByRole("button", {
        name: "TPOT · Mean：0 ms，查看数据说明",
      }).textContent,
    ).toBe("0");
    fireEvent.click(within(table).getByRole("button", { name: /TTFT · Mean/ }));
    const explanation = screen.getByRole("complementary", {
      name: "指标数据说明",
    });
    expect(explanation.textContent).toContain("0.025 s");
    expect(explanation.textContent).toContain("秒 × 1,000 = 毫秒");
  });

  it("distinguishes an unavailable recorded statistic from an absent statistic and exposes its reason", () => {
    show([
      metric("ttft", "am", 10),
      metric("ttft", "p90", null, {
        availability: "unavailable",
        reason: "non_streaming_response",
      }),
      metric("tpot", "am", 4),
    ]);
    expect(screen.getByLabelText("未记录").textContent).toBe("未记录");
    const unavailable = screen.getByRole("button", {
      name: /TTFT · P90：不可用/,
    });
    expect(unavailable.textContent).toBe("N/A");
    fireEvent.click(unavailable);
    expect(unavailable.getAttribute("aria-expanded")).toBe("true");
    const explanation = screen.getByRole("complementary", {
      name: "指标数据说明",
    });
    expect(explanation.textContent).toContain("非流式响应，无法计算逐输出指标");
    expect(explanation.textContent).toContain("non_streaming_response");
    expect(explanation.id).toBe(unavailable.getAttribute("aria-controls"));
  });

  it("keeps different trials and a run scope with the same id separate", () => {
    show([
      metric("ttft", "am", 10),
      metric("ttft", "am", 20, { scope_id: "trial-2" }),
      metric("ttft", "am", 30, { scope: "run" }),
    ]);
    const tables = screen.getAllByRole("table", { name: "请求延迟 · 分布" });
    expect(tables).toHaveLength(3);
    expect(
      tables.map(
        (table) =>
          within(table).getByRole("button", { name: /TTFT · Mean/ })
            .textContent,
      ),
    ).toEqual(["10", "20", "30"]);
    expect(
      screen.getByRole("region", { name: "轮次 2" }).textContent,
    ).toContain("20");
  });

  it("keeps scalar throughput separate without inventing percentile rows", () => {
    show(
      [
        metric("workload_rps", "value", 2.5, { unit: "req/s" }),
        metric("workload_completion", "value", 80, { unit: "tok/s" }),
        metric("decode_throughput", "am", 42, { unit: "tok/s" }),
        metric("decode_throughput", "p90", 52, { unit: "tok/s" }),
      ],
      "throughput",
    );
    const total = screen.getByRole("table", { name: "整体吞吐 · 汇总" });
    expect(
      within(total)
        .getAllByRole("rowheader")
        .map((cell) => cell.textContent),
    ).toEqual(["汇总"]);
    expect(within(total).queryByRole("rowheader", { name: "P90" })).toBeNull();
    expect(
      screen.getByRole("table", { name: "单请求吞吐 · 分布" }),
    ).toBeTruthy();
  });

  it("puts sample counts in their own table without applying time or ratio conversion", () => {
    show([
      metric("ttft", "am", 0.025, { unit: "s" }),
      metric("ttft", "std", 0.001, { unit: "s" }),
      metric("ttft", "n", 12, { unit: "samples" }),
      metric("ttft", "eligible_n", 11, { unit: "samples" }),
    ]);
    fireEvent.click(screen.getByText("更多统计与样本数"));
    const sampleTable = screen.getByRole("table", {
      name: "请求延迟 · 样本数",
    });
    expect(
      within(sampleTable).getByRole("columnheader", { name: "TTFT(samples)" }),
    ).toBeTruthy();
    expect(
      within(sampleTable).getByRole("button", {
        name: /TTFT · 样本数：12 samples/,
      }).textContent,
    ).toBe("12");
    const moreTable = screen.getByRole("table", {
      name: "请求延迟 · 更多统计",
    });
    expect(
      within(moreTable).getByRole("button", { name: /标准差：1 ms/ })
        .textContent,
    ).toBe("1");
  });

  it("retains custom metrics and statistics under other and preserves accessible provenance", () => {
    show(
      [
        metric("custom_gpu_queue", "custom_stat", 7, {
          unit: "ticks",
          source: "custom_plugin",
          formula_version: "custom-v2",
        }),
      ],
      "other",
    );
    fireEvent.click(screen.getByText("更多统计与样本数"));
    const cell = screen.getByRole("button", {
      name: /custom_gpu_queue · custom_stat：7 ticks/,
    });
    cell.focus();
    expect(document.activeElement).toBe(cell);
    fireEvent.click(cell);
    const explanation = screen.getByRole("complementary", {
      name: "指标数据说明",
    });
    expect(explanation.textContent).toContain("custom_plugin");
    expect(explanation.textContent).toContain("custom-v2");
    expect(explanation.textContent).toContain("trial-1");
    fireEvent.click(screen.getByRole("button", { name: "关闭数据说明" }));
    expect(
      screen.queryByRole("complementary", { name: "指标数据说明" }),
    ).toBeNull();
  });

  it("keeps estimated names and ratio evidence in the final metric matrix", () => {
    show(
      [
        metric("output_tokens_per_event_estimate", "am", 1.3, {
          unit: "tok/event",
          source: "estimated_protocol_events",
        }),
        metric("speculative_acceptance_proxy", "am", 0.125, {
          unit: "ratio",
          source: "estimated_protocol_events",
        }),
      ],
      "tokens",
    );
    fireEvent.click(screen.getByText("输出事件估算", { selector: "summary" }));
    expect(
      screen.getByRole("columnheader", { name: /每次输出的 token 数（估算）/ }),
    ).toBeTruthy();
    expect(
      screen.getByRole("columnheader", { name: /推测解码接受率（代理估算）/ }),
    ).toBeTruthy();
    fireEvent.click(
      screen.getByRole("button", { name: /代理估算） · Mean：12.5 %/ }),
    );
    const explanation = screen.getByRole("complementary", {
      name: "指标数据说明",
    });
    expect(explanation.textContent).toContain("0.125 ratio");
    expect(explanation.textContent).toContain("estimated_protocol_events");
  });

  it.each([
    {
      group: "latency",
      disclosure: "更多时间指标",
      primary: [metric("ttft", "am", 25)],
      secondary: [
        metric("response_drain", "am", 2),
        metric("session_duration", "am", 200),
        metric("scheduler_lag", "value", 0),
      ],
      primaryTables: ["请求延迟 · 分布"],
      secondaryTables: [
        "客户端耗时 · 分布",
        "会话耗时 · 分布",
        "调度与统计时段 · 汇总",
      ],
    },
    {
      group: "throughput",
      disclosure: "更多吞吐指标",
      primary: [
        metric("workload_completion", "value", 80, { unit: "tok/s" }),
        metric("decode_throughput", "am", 42, { unit: "tok/s" }),
      ],
      secondary: [
        metric("actual_request_rate", "value", 2, { unit: "req/s" }),
        metric("goodput_rate", "value", null, {
          availability: "unavailable",
          unit: "req/s",
        }),
      ],
      primaryTables: ["整体吞吐 · 汇总", "单请求吞吐 · 分布"],
      secondaryTables: ["到达速率 · 汇总", "有效吞吐 · 汇总"],
    },
    {
      group: "tokens",
      disclosure: "输出事件估算",
      primary: [
        metric("input_tokens", "am", 40, { unit: "tokens" }),
        metric("total_completion_tokens", "value", 960, { unit: "tokens" }),
      ],
      secondary: [
        metric("output_tokens_per_event_estimate", "am", 1.3, {
          unit: "tok/event",
        }),
      ],
      primaryTables: ["每请求 Token · 分布", "Token 汇总 · 汇总"],
      secondaryTables: ["输出事件估算 · 分布"],
    },
  ])(
    "keeps $group focused while making every additional table available on expansion",
    ({
      group,
      disclosure,
      primary,
      secondary,
      primaryTables,
      secondaryTables,
    }) => {
      show([...primary, ...secondary], group);
      for (const label of primaryTables)
        expect(screen.getByRole("table", { name: label })).toBeVisible();
      for (const label of secondaryTables)
        expect(screen.getByRole("table", { name: label })).not.toBeVisible();
      const summary = screen.getByText(disclosure, { selector: "summary" });
      expect(summary.closest("details")?.open).toBe(false);
      fireEvent.click(summary);
      for (const label of secondaryTables)
        expect(screen.getByRole("table", { name: label })).toBeVisible();
      expect(screen.getAllByRole("table")).toHaveLength(
        primaryTables.length + secondaryTables.length,
      );
    },
  );

  it("provides a named keyboard-focusable scroll region for every visible matrix", () => {
    show([metric("ttft", "am", 25)]);
    const scroll = screen.getByRole("region", {
      name: "请求延迟 · 分布，可横向滚动",
    });
    expect(scroll.tabIndex).toBe(0);
    scroll.focus();
    expect(document.activeElement).toBe(scroll);
    expect(
      within(scroll).getByRole("table", { name: "请求延迟 · 分布" }),
    ).toBeTruthy();
  });

  it("drops removed fake-zero metrics and keeps a measured zero and session incompleteness", () => {
    show(
      [
        metric("rejected", "value", 0, { unit: "requests" }),
        metric("expired", "value", 0, { unit: "requests" }),
        metric("partial_sessions", "value", 0, { unit: "sessions" }),
        metric("session_incomplete_count", "value", 2, { unit: "sessions" }),
        metric("cancellation_rate", "value", 0, { unit: "ratio" }),
      ],
      "requests",
    );
    expect(
      screen.queryByRole("columnheader", {
        name: /rejected|expired|partial_sessions|被拒绝|等待超时|未完整结束/,
      }),
    ).toBeNull();
    expect(screen.queryByRole("table", { name: /取消与拒绝/ })).toBeNull();
    expect(screen.getByRole("table", { name: "取消 · 汇总" })).toBeTruthy();
    expect(
      screen.getByRole("columnheader", { name: /未完成的会话数/ }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: /未完成的会话数 · 汇总：2 sessions/ })
        .textContent,
    ).toBe("2");
    expect(
      screen.getByRole("button", { name: /请求取消率 · 汇总：0 %/ })
        .textContent,
    ).toBe("0");
  });

  it("does not revive removed metrics under other", () => {
    show(
      [
        metric("rejected", "value", 0, { unit: "requests" }),
        metric("expired", "value", 0, { unit: "requests" }),
        metric("partial_sessions", "value", 0, { unit: "sessions" }),
        metric("custom_gpu_queue", "value", 3, { unit: "ticks" }),
      ],
      "other",
    );
    expect(screen.queryByText(/rejected|expired|partial_sessions/)).toBeNull();
    expect(
      screen.getByRole("columnheader", { name: /custom_gpu_queue/ }),
    ).toBeTruthy();
  });

  it("shows N/A for an unavailable stored zero and keeps a measured zero", () => {
    show([
      metric("ttft", "am", 0, {
        availability: "unavailable",
        reason: "non_streaming_response",
        value_text: "0",
      }),
      metric("tpot", "am", 0),
    ]);
    const unavailable = screen.getByRole("button", {
      name: /TTFT · Mean：不可用/,
    });
    expect(unavailable.textContent).toBe("N/A");
    fireEvent.click(unavailable);
    const explanation = screen.getByRole("complementary", {
      name: "指标数据说明",
    });
    expect(explanation.textContent).toContain("N/A");
    expect(explanation.textContent).not.toMatch(/原始值\s*0/);
    expect(
      screen.getByRole("button", { name: /TPOT · Mean：0 ms/ }).textContent,
    ).toBe("0");
  });

  it("hides removed metric rows and does not print an unavailable zero", () => {
    render(
      <Table
        rows={[
          {
            metric: "rejected",
            statistic: "value",
            value: 0,
            unit: "requests",
            availability: "available",
          },
          {
            metric: "ttft",
            statistic: "value",
            value: 0,
            unit: "s",
            availability: "unavailable",
            reason: "non_streaming_response",
          },
          {
            metric: "e2e",
            statistic: "value",
            value: 0,
            unit: "s",
            availability: "available",
          },
        ]}
        columns={["metric", "value", "availability"]}
        label="请求指标"
      />,
    );
    const table = screen.getByRole("table", { name: "请求指标" });
    expect(within(table).queryByText(/rejected|被拒绝/)).toBeNull();
    expect(within(table).getByText("N/A").getAttribute("title")).toBe("N/A");
    expect(within(table).getByText("0")).toBeTruthy();
  });

  it("reports an empty group without inventing columns and publishes navigable group metadata", () => {
    show([metric("ttft", "am", 5)], "tokens");
    expect(screen.getByRole("status").textContent).toContain(
      "当前范围没有这组指标记录",
    );
    expect(screen.queryByRole("table")).toBeNull();
    expect(RESULT_METRIC_GROUPS.map((group) => group.id)).toEqual([
      "latency",
      "throughput",
      "tokens",
      "concurrency",
      "requests",
      "cache",
      "other",
    ]);
  });
});
