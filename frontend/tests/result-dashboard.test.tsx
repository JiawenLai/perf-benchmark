import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import ResultDashboard from "../src/ResultDashboard";
import {
  availableAxes,
  displayValue,
  indexMetrics,
  latencyThroughputChart,
  loadDescription,
  loadValue,
  metricChart,
  type ChartContext,
} from "../src/result-dashboard-model";
import type { Row } from "../src/api";

vi.mock("../src/PlotlyGraph", () => ({
  default: ({ data, layout }: { data: unknown; layout: unknown }) => (
    <div
      data-testid="dashboard-chart"
      data-figure={JSON.stringify({ data, layout })}
    />
  ),
}));

const trial = (id: string, concurrency: number, extra: Row = {}): Row => ({
  trial_id: id,
  name: `opaque-${id}`,
  load_profile: { mode: "closed_loop", target_concurrency: concurrency },
  ...extra,
});
const row = (
  trialId: string,
  metric: string,
  value: number | null,
  statistic = "value",
  unit = "requests",
  extra: Row = {},
): Row => ({
  scope: "trial",
  scope_id: trialId,
  metric,
  statistic,
  value,
  unit,
  availability: "available",
  source: "measurement",
  state: "final",
  ...extra,
});
const context = (trials: Row[], rows: Row[]): ChartContext => ({
  trials,
  index: indexMetrics(rows),
  labels: { a: "轮次 A", b: "轮次 B", c: "轮次 C" },
  axis: "concurrency",
});

beforeEach(() => {
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      callback: (entries: { isIntersecting: boolean }[]) => void;
      constructor(callback: (entries: { isIntersecting: boolean }[]) => void) {
        this.callback = callback;
      }
      observe() {
        this.callback([{ isIntersecting: true }]);
      }
      disconnect() {}
    },
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("final result load and metric semantics", () => {
  it("shows one focus chart at a time, switches six formal views and retains all twelve full results", () => {
    const rows = [
      row("a", "workload_rps", 12, "value", "req/s"),
      row("a", "workload_prompt", 120, "value", "tokens/s"),
      row("a", "workload_completion", 80, "value", "tokens/s"),
      row("a", "e2e", 0.6, "p99", "s"),
      ...["am", "p90", "p99"].map((statistic) =>
        row("a", "ttft", 0.4, statistic, "s"),
      ),
      row("a", "succeeded", 12),
      row("a", "failed", 0),
      row("a", "cancelled", 0),
      row("a", "actual_in_flight_concurrency", 2, "value", "requests"),
      row("a", "request_pending_depth", 0, "value", "requests"),
    ];
    const props = {
      id: "run",
      trials: [trial("a", 2)],
      rows,
      scopeLabels: { a: "轮次 A" },
    };
    const onTrial = vi.fn();
    const view = render(
      <ResultDashboard {...props} presentation="focus" onTrial={onTrial} />,
    );
    expect(view.container.querySelectorAll(".result-chart-card")).toHaveLength(
      1,
    );
    expect(screen.getByRole("region", { name: "吞吐与延迟" })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Token 缓存" })).toBeNull();
    const selector = screen.getByRole("combobox", { name: "主图" });
    expect(within(selector).getAllByRole("option")).toHaveLength(6);
    expect(screen.queryByRole("combobox", { name: "负载横轴" })).toBeNull();
    const first = JSON.parse(
      screen.getByTestId("dashboard-chart").getAttribute("data-figure")!,
    );
    expect(first.layout.height).toBe(350);
    expect(first.data[0]).toMatchObject({
      type: "scatter",
      mode: "markers",
      x: [12],
      y: [600],
    });
    fireEvent.change(screen.getByRole("combobox", { name: "当前轮次" }), {
      target: { value: "a" },
    });
    expect(onTrial).toHaveBeenCalledWith("a");
    const figures = [];
    for (const [value, title] of [
      ["tradeoff", "吞吐与延迟"],
      ["requests", "请求吞吐"],
      ["tokens", "Token 吞吐"],
      ["ttft", "TTFT"],
      ["outcomes", "请求结果"],
      ["occupancy", "并发与等待队列"],
    ]) {
      fireEvent.change(selector, { target: { value } });
      expect(
        view.container.querySelectorAll(".result-chart-card"),
      ).toHaveLength(1);
      expect(screen.getByRole("region", { name: title })).toBeTruthy();
      expect(screen.getAllByTestId("dashboard-chart")).toHaveLength(1);
      figures.push(
        JSON.parse(
          screen.getByTestId("dashboard-chart").getAttribute("data-figure")!,
        ),
      );
    }
    expect(figures.every((figure) => figure.layout.xaxis.type !== "date")).toBe(
      true,
    );
    expect(
      figures.some((figure) =>
        figure.data.some((trace: { type: string }) => trace.type === "bar"),
      ),
    ).toBe(true);
    expect(
      figures.some((figure) =>
        figure.data.some((trace: { type: string }) => trace.type === "scatter"),
      ),
    ).toBe(true);
    view.rerender(<ResultDashboard {...props} />);
    expect(view.container.querySelectorAll(".result-chart-card")).toHaveLength(
      12,
    );
    expect(screen.getByRole("region", { name: "Token 缓存" })).toBeTruthy();
    expect(
      screen.getByRole("region", { name: "推测解码 · 代理估算" }),
    ).toBeTruthy();
  });

  it("renders a compact support chart without selectors and preserves repeated independent trials", () => {
    const view = render(
      <ResultDashboard
        id="run"
        presentation="support"
        trials={[trial("a", 2), trial("b", 2), { trial_id: "c" }]}
        rows={[
          row("a", "workload_rps", 12, "value", "req/s"),
          row("b", "workload_rps", 14, "value", "req/s"),
          row("c", "workload_rps", 9, "value", "req/s"),
        ]}
        scopeLabels={{ a: "轮次 A", b: "轮次 B", c: "轮次 C" }}
      />,
    );
    expect(view.container.querySelectorAll(".result-chart-card")).toHaveLength(
      1,
    );
    expect(screen.getByRole("region", { name: "请求吞吐" })).toBeTruthy();
    expect(screen.queryAllByRole("combobox")).toHaveLength(0);
    expect(screen.queryByLabelText("独立负载点")).toBeNull();
    const figure = JSON.parse(
      screen.getByTestId("dashboard-chart").getAttribute("data-figure")!,
    );
    expect(figure.layout.height).toBe(170);
    expect(figure.data[0]).toMatchObject({
      type: "bar",
      x: ["轮次 A", "轮次 B", "轮次 C"],
      y: [12, 14, 9],
    });
  });

  it("keeps unavailable focus data empty without manufacturing a throughput and latency pair", () => {
    render(
      <ResultDashboard
        id="run"
        presentation="focus"
        trials={[trial("a", 2)]}
        rows={[row("a", "e2e", 0.6, "p99", "s")]}
        scopeLabels={{ a: "轮次 A" }}
      />,
    );
    expect(screen.queryByTestId("dashboard-chart")).toBeNull();
    expect(screen.getByRole("status").textContent).toContain(
      "暂无可绘制的正式数值",
    );
    expect(
      screen.getByRole("region", { name: "吞吐与延迟" }).textContent,
    ).toContain("N/A");
  });

  it("uses recorded target load and never treats a rate-mode concurrency cap or name as target concurrency", () => {
    const rate = {
      trial_id: "a",
      name: "max_concurrency-999",
      load_profile: { target_request_rate: 25, max_concurrency: 8 },
    };
    expect(loadValue(rate, "concurrency")).toBeNull();
    expect(loadValue(rate, "request_rate")).toBe(25);
    expect(availableAxes([rate])).toEqual(["request_rate", "trial"]);
    expect(loadDescription(rate)).toBe("目标 25 req/s · 并发上限 8");
  });

  it("accepts typed comparison concurrency while preserving ramp and repetition as separate points", () => {
    const repeat = trial("a", 2, {
      comparison: {
        axis_name: "max_concurrency",
        axis_value: 4,
        axis_unit: "requests",
      },
      repetition: { index: 0, expected: 2 },
    });
    expect(loadValue(repeat, "concurrency")).toBe(4);
    const ramp = trial("b", 2, {
      load_profile: {
        target_request_rate: 10,
        load: { ramp_up_s: 30, hold_s: 60 },
      },
    });
    expect(loadDescription(ramp)).toContain("爬坡 30s");
    expect(loadDescription(ramp)).toContain("保持 60s");
    expect(loadValue(ramp, "request_rate")).toBe(10);
  });

  it("keeps repeated numeric load points independent and does not interpolate or aggregate them", () => {
    const chart = metricChart(
      context(
        [trial("a", 4), trial("b", 4)],
        [row("a", "workload_rps", 20), row("b", "workload_rps", 24)],
      ),
      [{ metric: "workload_rps", statistic: "value", label: "吞吐" }],
    );
    expect(chart.traces[0]).toMatchObject({
      type: "scatter",
      mode: "markers",
      x: [4, 4],
      y: [20, 24],
      connectgaps: false,
    });
    expect(chart.cells.map((cell) => cell.trial)).toEqual(["a", "b"]);
  });

  it("separates unknown load from numeric axes without dropping the trial in categorical mode", () => {
    const ctx = context(
      [trial("a", 2), { trial_id: "b", name: "concurrency-64" }],
      [row("a", "workload_rps", 8), row("b", "workload_rps", 9)],
    );
    const series = [
      { metric: "workload_rps", statistic: "value", label: "吞吐" },
    ];
    expect(metricChart(ctx, series).excluded).toBe(1);
    expect(
      metricChart({ ...ctx, axis: "trial" }, series).traces[0],
    ).toMatchObject({ x: ["轮次 A", "轮次 B"], y: [8, 9], type: "bar" });
  });

  it("keeps zero, unavailable, absent statistic and run aggregate distinct, converting units only for display", () => {
    const rows = [
      row("a", "ttft", 0, "p90", "s"),
      row("b", "ttft", 7, "p90", "s", {
        availability: "unavailable",
        reason: "non_streaming_response",
      }),
      row("a", "ttft", 123, "p90", "s", { scope: "run" }),
    ];
    const chart = metricChart(
      context([trial("a", 1), trial("b", 2), trial("c", 3)], rows),
      [{ metric: "ttft", statistic: "p90", label: "P90" }],
    );
    expect(chart.traces[0]).toMatchObject({ y: [0, null, null] });
    const trace = chart.traces[0] as { customdata?: string[][] };
    expect(trace.customdata?.[0]?.[6]).toBe("0");
    expect(trace.customdata?.[1]?.[6]).toBe("N/A");
    expect(chart.cells[0].unit).toBe("ms");
    expect(chart.cells[1].row?.reason).toBe("non_streaming_response");
    expect(chart.cells[2].row).toBeUndefined();
    expect(displayValue(row("a", "ttft", 1.25, "p99", "s"))).toBe(1250);
    expect(
      displayValue(
        row("a", "token_cache_token_hit_rate", 0.25, "value", "ratio"),
      ),
    ).toBe(25);
    expect(rows[0].unit).toBe("s");
  });

  it("uses named quantile dots for one trial and never invents percentile values for scalar throughput", () => {
    const ctx = context(
      [trial("a", 1)],
      [
        row("a", "ttft", 0.3, "am", "s"),
        row("a", "ttft", 0.8, "p99", "s"),
        row("a", "workload_rps", 4),
      ],
    );
    const chart = metricChart(
      ctx,
      [
        { metric: "ttft", statistic: "am", label: "Mean" },
        { metric: "ttft", statistic: "p90", label: "P90" },
        { metric: "ttft", statistic: "p99", label: "P99" },
      ],
      "quantiles",
    );
    expect(
      chart.traces.map((trace) => ("x" in trace ? trace.x : null)),
    ).toEqual([["Mean"], ["P90"], ["P99"]]);
    expect(
      chart.traces.map((trace) => ("y" in trace ? trace.y : null)),
    ).toEqual([[300], [null], [800]]);
    expect(
      metricChart(ctx, [
        { metric: "workload_rps", statistic: "p90", label: "P90" },
      ]).cells[0].value,
    ).toBeNull();
  });

  it("pairs throughput and latency from the same trial and suppresses incomplete pairs", () => {
    const ctx = context(
      [trial("a", 1), trial("b", 2)],
      [
        row("a", "workload_rps", 10, "value", "req/s"),
        row("a", "e2e", 0.5, "p99", "s"),
        row("b", "e2e", 0.8, "p99", "s"),
      ],
    );
    const chart = latencyThroughputChart(ctx, "p99");
    expect(chart.traces[0]).toMatchObject({ x: [10], y: [500] });
    expect(chart.traces[1]).toMatchObject({ x: [null], y: [null] });
    expect(
      chart.cells
        .filter((cell) => cell.value === null)
        .map((cell) => cell.series),
    ).toEqual(["实测请求吞吐"]);
  });
});

describe("final result dashboard", () => {
  it("renders multiple chart types without time axes, highlights a trial and keeps estimates explicit", () => {
    const onTrial = vi.fn();
    render(
      <ResultDashboard
        id="run"
        trials={[trial("a", 1), trial("b", 2)]}
        rows={[
          row("a", "workload_rps", 1, "value", "req/s"),
          row("b", "workload_rps", 2, "value", "req/s"),
          row("a", "ttft", 0.1, "p99", "s"),
          row("a", "succeeded", 12),
          row("b", "succeeded", 15),
          row("a", "input_tokens", 64, "am", "tokens"),
          row("b", "input_tokens", 128, "am", "tokens"),
          row("a", "speculative_acceptance_proxy", 0.2, "am", "ratio", {
            source: "estimated_protocol_events",
          }),
        ]}
        scopeLabels={{ a: "轮次 A", b: "轮次 B" }}
        selectedTrial="b"
        onTrial={onTrial}
      />,
    );
    const figures = screen
      .getAllByTestId("dashboard-chart")
      .map((node) => JSON.parse(node.getAttribute("data-figure")!));
    expect(figures.every((figure) => figure.layout.xaxis.type !== "date")).toBe(
      true,
    );
    expect(
      new Set(
        figures.flatMap((figure) =>
          figure.data.map((trace: Row) => trace.type),
        ),
      ),
    ).toEqual(new Set(["bar", "scatter"]));
    expect(figures.some((figure) => figure.layout.barmode === "stack")).toBe(
      true,
    );
    expect(
      screen.getByText("从协议输出事件推导；不是服务端实测接受率"),
    ).toBeTruthy();
    const loadPoints = screen.getByRole("generic", { name: "独立负载点" });
    expect(
      within(loadPoints)
        .getByRole("button", { name: /轮次 B/ })
        .getAttribute("aria-pressed"),
    ).toBe("true");
    fireEvent.click(within(loadPoints).getByRole("button", { name: /轮次 A/ }));
    expect(onTrial).toHaveBeenCalledWith("a");
    expect(screen.queryByLabelText(/开始时间/)).toBeNull();
  });

  it("shows zero cache coverage alongside unavailable hit rate with its reason instead of claiming zero hits", () => {
    render(
      <ResultDashboard
        id="run"
        trials={[trial("a", 1)]}
        rows={[
          row("a", "token_cache_observation_rate", 0, "value", "ratio", {
            source: "server_usage",
          }),
          row("a", "token_cache_token_hit_rate", null, "value", "ratio", {
            availability: "unavailable",
            reason: "usage_not_reported",
          }),
        ]}
        scopeLabels={{ a: "轮次 A" }}
      />,
    );
    const card = screen.getByRole("region", { name: "Token 缓存" });
    expect(within(card).getByText("服务未返回 token 用量")).toBeTruthy();
    const chart = JSON.parse(
      within(card).getByTestId("dashboard-chart").getAttribute("data-figure")!,
    );
    expect(
      chart.data.map((trace: { name: string; y: unknown }) => [
        trace.name,
        trace.y,
      ]),
    ).toEqual([
      ["输入 Token 命中率", [null]],
      ["可观测覆盖", [0]],
      ["Prometheus 命中率", [null]],
    ]);
  });
});
