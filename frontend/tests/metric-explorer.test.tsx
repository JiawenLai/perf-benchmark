import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import MetricExplorer from "../src/MetricExplorer";
import {
  metricOptions,
  axisValue,
  metricDisplay,
  trialLoadAxis,
} from "../src/metric-options";
import type { Row } from "../src/api";

vi.mock("../src/D3Chart", () => ({
  default: ({ series }: { series: unknown }) => (
    <div data-testid="plot" data-values={JSON.stringify(series)} />
  ),
}));
afterEach(cleanup);
it("retains selected statistics when the current window lacks them", () => {
  render(
    <MetricExplorer
      rows={[
        {
          scope: "trial",
          scope_id: "a",
          metric: "ttft",
          statistic: "am",
          unit: "s",
          value: 0.2,
          availability: "available",
        },
      ]}
      trials={[{ trial_id: "a", load_profile: { target_concurrency: 4 } }]}
      params={
        new URLSearchParams(
          "result_metric=ttft&result_stats=p95&plot_view=table",
        )
      }
      onChange={vi.fn()}
    />,
  );
  expect(screen.getByRole("checkbox", { name: "P95 分位值" })).toBeChecked();
  expect(
    screen.getByRole("checkbox", { name: "算术平均值" }),
  ).not.toBeChecked();
  expect(screen.getByText(/当前窗口未记录/)).toBeInTheDocument();
  expect(screen.getByRole("table")).toHaveTextContent("不可用");
  expect(screen.getByRole("table")).not.toHaveTextContent("200");
});
it("does not convert sample counts using the latency metric unit", () => {
  expect(
    metricDisplay({
      statistic: "n",
      value: 42,
      unit: "s",
      availability: "available",
    }),
  ).toEqual({ value: 42, unit: "样本" });
});
const rows: Row[] = [
  {
    scope: "trial",
    scope_id: "a",
    metric: "workload_rps",
    statistic: "value",
    unit: "req/s",
    value: 0,
    availability: "available",
  },
  {
    scope: "trial",
    scope_id: "a",
    metric: "ttft",
    statistic: "p95",
    unit: "s",
    value: 0.2,
    availability: "available",
  },
  {
    scope: "trial",
    scope_id: "b",
    metric: "ttft",
    statistic: "p95",
    unit: "s",
    value: 9,
    availability: "unavailable",
    reason: "non_streaming_response",
  },
];
it("derives only recorded pairs and keeps zero, missing facts and display units distinct", () => {
  expect(metricOptions(rows).map((o) => o.key)).toEqual([
    "ttft:p95",
    "workload_rps:value",
  ]);
  expect(axisValue(rows, { trial_id: "a" }, "workload_rps:value").value).toBe(
    0,
  );
  expect(axisValue(rows, { trial_id: "a" }, "ttft:p95")).toMatchObject({
    value: 200,
    unit: "ms",
  });
  expect(axisValue(rows, { trial_id: "b" }, "ttft:p95").value).toBeNull();
  expect(
    axisValue(rows, { trial_id: "b" }, "workload_rps:value").value,
  ).toBeNull();
});
it("uses actual statistic options, switches chart/table and preserves missing rows", () => {
  const change = vi.fn();
  const view = render(
    <MetricExplorer
      rows={rows}
      trials={[
        {
          trial_id: "a",
          name: "并发 4",
          load_profile: { target_concurrency: 4 },
        },
        {
          trial_id: "b",
          name: "并发 8",
          load_profile: { target_concurrency: 8 },
        },
      ]}
      params={
        new URLSearchParams("result_metric=ttft&result_stats=p95&trial=a")
      }
      onChange={change}
    />,
  );
  expect(screen.getByLabelText("横轴负载")).toHaveValue("concurrency");
  expect(screen.getByText(/不可用值不补零/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "表格" }));
  expect(change).toHaveBeenCalledWith({ plot_view: "table" });
  view.rerender(
    <MetricExplorer
      rows={rows}
      trials={[
        {
          trial_id: "a",
          name: "并发 4",
          load_profile: { target_concurrency: 4 },
        },
        {
          trial_id: "b",
          name: "并发 8",
          load_profile: { target_concurrency: 8 },
        },
      ]}
      params={
        new URLSearchParams(
          "result_metric=ttft&result_stats=p95&plot_view=table&trial=a",
        )
      }
      onChange={change}
    />,
  );
  expect(screen.getByRole("table")).toHaveTextContent("200");
  expect(screen.getByRole("table")).toHaveTextContent("非流式响应");
  expect(screen.getByRole("table")).toHaveTextContent("并发 8");
});

it("uses target request rate for open-loop even with a concurrency cap and keeps sessions distinct", () => {
  expect(
    trialLoadAxis({
      load_profile: { target_request_rate: 10, max_concurrency: 32 },
    }),
  ).toBe("request_rate");
  expect(
    trialLoadAxis({
      load_profile: { target_session_rate: 2, max_concurrency: 32 },
    }),
  ).toBe("session_rate");
  expect(trialLoadAxis({ load_profile: { max_concurrency: 32 } })).toBeNull();
});

it("plots one series per statistic across all Trials, keeping missing points null", () => {
  const extra = [
    ...rows,
    {
      scope: "trial",
      scope_id: "a",
      metric: "ttft",
      statistic: "p99",
      value: 0.4,
      unit: "s",
      availability: "available",
    },
  ];
  render(
    <MetricExplorer
      rows={extra}
      trials={[
        {
          trial_id: "b",
          load_profile: { target_request_rate: 20, max_concurrency: 64 },
        },
        {
          trial_id: "a",
          load_profile: { target_request_rate: 10, max_concurrency: 64 },
        },
      ]}
      params={
        new URLSearchParams("trial=a&result_metric=ttft&result_stats=p95,p99")
      }
      onChange={vi.fn()}
    />,
  );
  const data = JSON.parse(
    screen.getAllByTestId("plot")[1].getAttribute("data-values")!,
  );
  expect(data).toHaveLength(2);
  expect(data[0].points.map((p: { x: number }) => p.x)).toEqual([10, 20]);
  expect(data[0].points.map((p: { y: number | null }) => p.y)).toEqual([
    200,
    null,
  ]);
  expect(data[1].points.map((p: { y: number | null }) => p.y)).toEqual([
    400,
    null,
  ]);
  expect(data.map((s: { id: string }) => s.id)).toEqual([
    "ttft:p95",
    "ttft:p99",
  ]);
  expect(screen.getByLabelText("横轴负载")).toHaveValue("request_rate");
});
