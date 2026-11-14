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
import { DEFAULT_DISPLAY, saveDisplay } from "../src/display-preferences";

vi.mock("../src/D3Chart", () => ({
  default: (props: Record<string, unknown>) => (
    <div data-testid="dashboard-chart" data-figure={JSON.stringify(props)} />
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
  localStorage.clear();
  cleanup();
  vi.unstubAllGlobals();
});

describe("final result load and metric semantics", () => {
  it.each(["scene-only", "invalid-storage"])(
    "retains the default result layout and statistics with %s preferences",
    (stored) => {
      if (stored === "scene-only") {
        saveDisplay({
          ...DEFAULT_DISPLAY,
          scene: {
            ...DEFAULT_DISPLAY.scene,
            rows: 1,
            columns: 1,
            statistics: ["p95"],
          },
        });
      } else {
        localStorage.setItem("perf-benchmark.display.v1", "invalid JSON");
      }
      const view = render(
        <ResultDashboard
          id="run"
          trials={[trial("a", 2)]}
          rows={["am", "p90", "p99"].flatMap((statistic, index) => [
            row("a", "ttft", 0.1 + index, statistic, "s"),
            row("a", "input_tokens", 100 + index, statistic, "tokens"),
            row("a", "output_tokens", 20 + index, statistic, "tokens"),
          ])}
          scopeLabels={{ a: "A" }}
        />,
      );
      expect(
        view.container.querySelectorAll(".result-chart-card"),
      ).toHaveLength(12);
      expect(screen.queryByRole("region", { name: "结果图表布局" })).toBeNull();
      expect(screen.getByRole("heading", { name: "负载与产出" })).toBeTruthy();
      const tokenFigure = JSON.parse(
        within(screen.getByRole("region", { name: "每请求 Token" }))
          .getByTestId("dashboard-chart")
          .getAttribute("data-figure")!,
      );
      expect(
        tokenFigure.series.map((series: { id: string }) => series.id),
      ).toEqual(["input_tokens:am", "output_tokens:am"]);
      const latencyFigure = JSON.parse(
        within(screen.getByRole("region", { name: "TTFT" }))
          .getByTestId("dashboard-chart")
          .getAttribute("data-figure")!,
      );
      expect(
        latencyFigure.series.map((series: { id: string }) => series.id),
      ).toEqual(["ttft:am", "ttft:p90", "ttft:p99"]);
    },
  );
  it("applies saved chart, metric, statistic and page layout choices", () => {
    saveDisplay({
      ...DEFAULT_DISPLAY,
      results: {
        ...DEFAULT_DISPLAY.results,
        charts: ["latency"],
        metrics: ["ttft", "e2e"],
        statistics: ["p95"],
        rows: 1,
        columns: 1,
      },
    });
    render(
      <ResultDashboard
        id="x"
        trials={[trial("a", 1)]}
        rows={[
          row("a", "ttft", 0.1, "p95", "s"),
          row("a", "e2e", 0.4, "p95", "s"),
        ]}
        scopeLabels={{ a: "A" }}
      />,
    );
    expect(screen.getByRole("heading", { name: "TTFT" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "E2E" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "请求吞吐" })).toBeNull();
    const figure = JSON.parse(
      screen.getByTestId("dashboard-chart").getAttribute("data-figure")!,
    );
    expect(figure.series).toHaveLength(1);
    expect(figure.series[0].label).toContain("P95");
    fireEvent.click(screen.getByRole("button", { name: "下一页图表" }));
    expect(screen.getByRole("heading", { name: "E2E" })).toBeTruthy();
  });
  it("retains all twelve detailed result charts", () => {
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
    const view = render(<ResultDashboard {...props} />);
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
    expect(figure.height).toBe(170);
    expect(figure.series[0]).toMatchObject({
      kind: "bar",
      points: [
        { x: "轮次 A", y: 12 },
        { x: "轮次 B", y: 14 },
        { x: "轮次 C", y: 9 },
      ],
    });
  });

  it("keeps unavailable tradeoff data empty without manufacturing a throughput and latency pair", () => {
    render(
      <ResultDashboard
        id="run"
        trials={[trial("a", 2)]}
        rows={[row("a", "e2e", 0.6, "p99", "s")]}
        scopeLabels={{ a: "轮次 A" }}
      />,
    );
    const chart = within(screen.getByRole("region", { name: "吞吐与延迟" }));
    expect(chart.queryByTestId("dashboard-chart")).toBeNull();
    expect(chart.getByRole("status").textContent).toContain(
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
    expect(chart.series[0]).toMatchObject({
      kind: "scatter",
      points: [
        { x: 4, y: 20 },
        { x: 4, y: 24 },
      ],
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
      metricChart({ ...ctx, axis: "trial" }, series).series[0],
    ).toMatchObject({
      kind: "bar",
      points: [
        { x: "轮次 A", y: 8 },
        { x: "轮次 B", y: 9 },
      ],
    });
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
    expect(chart.series[0].points.map((p) => p.y)).toEqual([0, null, null]);
    expect(chart.cells[0].row?.value).toBe(0);
    expect(chart.cells[1].value).toBeNull();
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
    expect(chart.series.map((trace) => trace.points.map((p) => p.x))).toEqual([
      [1],
      [1],
      [1],
    ]);
    expect(chart.series.map((trace) => trace.points.map((p) => p.y))).toEqual([
      [300],
      [null],
      [800],
    ]);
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
    expect(chart.series[0].points).toMatchObject([
      { x: 10, y: 500 },
      { x: null, y: 800 },
    ]);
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
    expect(figures.every((figure) => figure.xType !== "time")).toBe(true);
    expect(figures.every((figure) => figure.selected === "b")).toBe(true);
    expect(
      new Set(
        figures.flatMap((figure) =>
          figure.series.map((trace: Row) => trace.kind),
        ),
      ),
    ).toEqual(new Set(["bar", "scatter"]));
    expect(figures.some((figure) => figure.stacked === true)).toBe(true);
    expect(
      screen.getByText("从协议输出事件推导；不是服务端实测接受率"),
    ).toBeTruthy();
    expect(screen.queryByRole("generic", { name: "独立负载点" })).toBeNull();
    expect(screen.getByRole("heading", { name: "负载与产出" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "请求延迟" })).toBeTruthy();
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
      chart.series.map(
        (s: { label: string; points: { y: number | null }[] }) => [
          s.label,
          s.points.map((p) => p.y),
        ],
      ),
    ).toEqual([
      ["输入 Token 命中率", [null]],
      ["可观测覆盖", [0]],
      ["Prometheus 命中率", [null]],
    ]);
  });
});
