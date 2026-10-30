import { afterEach, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import ResultSummary from "../src/ResultSummary";
import type { Row } from "../src/api";
import { trialLabel } from "../src/labels";

afterEach(cleanup);
const metric = (scope: string, id: string, value: number): Row => ({
  scope,
  scope_id: id,
  metric: "e2e",
  statistic: "p99",
  value,
  unit: "s",
  availability: "available",
});

it("reads the exact Run or Trial fact without combining other Trials", () => {
  const rows = [
    metric("run", "run", 0.5),
    metric("trial", "a", 1),
    metric("trial", "b", 3),
  ];
  const view = render(
    <ResultSummary
      rows={rows}
      scope="run"
      scopeId="run"
      controls="任务汇总"
      onTrial={vi.fn()}
    />,
  );
  const value = () => screen.getByText("E2E · P99").parentElement!;
  expect(within(value()).getByText("500")).toBeInTheDocument();
  expect(within(value()).getByText("ms")).toBeInTheDocument();
  view.rerender(
    <ResultSummary
      rows={rows}
      scope="trial"
      scopeId="b"
      controls="轮次 2"
      onTrial={vi.fn()}
    />,
  );
  expect(within(value()).getByText("3,000")).toBeInTheDocument();
  view.rerender(
    <ResultSummary
      rows={rows.filter((row) => row.scope !== "run")}
      scope="run"
      scopeId="run"
      controls="任务汇总"
      onTrial={vi.fn()}
    />,
  );
  const table = screen.getByRole("table");
  expect(within(table).getByText("1,000")).toBeInTheDocument();
  expect(within(table).getByText("3,000")).toBeInTheDocument();
  expect(within(table).queryByText("2,000")).not.toBeInTheDocument();
  expect(screen.getByText(/不合并不同负载/)).toBeInTheDocument();
});

it("preserves zero and the reason a numeric fact is unavailable", () => {
  const rows: Row[] = [
    {
      ...metric("run", "run", 0),
      metric: "workload_rps",
      statistic: "value",
      unit: "req/s",
    },
    {
      ...metric("run", "run", 12),
      availability: "unavailable",
      reason: "non_streaming_response",
    },
  ];
  render(
    <ResultSummary
      rows={rows}
      scope="run"
      scopeId="run"
      controls="任务汇总"
      onTrial={vi.fn()}
    />,
  );
  expect(
    within(screen.getByText("请求吞吐").parentElement!).getByText("0"),
  ).toBeInTheDocument();
  const e2e = screen.getByText("E2E · P99").parentElement!;
  expect(within(e2e).getByText("不可用")).toBeInTheDocument();
  expect(within(e2e).getByText(/非流式响应/)).toBeInTheDocument();
  expect(within(e2e).queryByText("12,000")).not.toBeInTheDocument();
});

it("selects the exact Trial from its summary row and keeps metric labels available", () => {
  const select = vi.fn();
  render(
    <ResultSummary
      rows={[{ ...metric("trial", "b", 0), name: "并发 8" }]}
      scope="run"
      scopeId="r"
      controls={null}
      onTrial={select}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "查看 并发 8 的指标" }));
  expect(select).toHaveBeenCalledWith("b");
  expect(screen.getByText("0").closest("td")).toHaveAttribute(
    "data-label",
    "E2E · P99",
  );
});

it("names the ordinal and stored configuration without inventing load values", () => {
  expect(trialLabel({ ordinal: 0, name: "并发 8" })).toBe("轮次 1 · 并发 8");
  expect(trialLabel({ ordinal: 0, name: "轮次 1" })).toBe("轮次 1");
  expect(trialLabel({ name: "自定义负载" })).toBe("自定义负载");
});

it("configures columns from recorded pairs and retains unavailable selections", () => {
  const onColumns = vi.fn();
  render(
    <ResultSummary
      rows={[metric("trial", "a", 1)]}
      scope="run"
      scopeId="r"
      controls={null}
      onTrial={vi.fn()}
      columns={["e2e:p99", "ttft:p95"]}
      onColumns={onColumns}
    />,
  );
  const details = screen.getByText("显示指标（2）").closest("details")!;
  details.open = true;
  expect(within(details).getAllByRole("checkbox")).toHaveLength(2);
  fireEvent.click(within(details).getByRole("checkbox", { name: /ttft:p95/ }));
  expect(onColumns).toHaveBeenCalledWith(["e2e:p99"]);
  expect(screen.getByRole("table")).toHaveTextContent("未记录此统计值");
});
