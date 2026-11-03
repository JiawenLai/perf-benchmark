import { createRef } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import ComparisonResult, { type Comparison } from "../src/ComparisonResult";
vi.mock("../src/Plot", () => ({ default: () => null }));
afterEach(cleanup);
const response: Comparison = {
  conditions: [],
  metrics: [],
  load_qualified: [],
  repetitions: [],
  quality: [],
  source_content: "原始数据内容一致性未验证",
  directly_comparable: true,
};
function show(data: Comparison) {
  render(
    <MemoryRouter>
      <ComparisonResult
        data={data}
        baseline="a"
        candidate="b"
        baselineTrial={null}
        candidateTrial={null}
        returnTo="/runs"
        conclusionRef={createRef()}
      />
    </MemoryRouter>,
  );
}
it("keeps absent load evidence unknown even when server conditions are comparable", () => {
  show(response);
  const conclusion = screen.getByRole("region", { name: "比较结论" });
  expect(conclusion).not.toHaveClass("success");
  expect(conclusion).toHaveTextContent("基准负载证据未记录");
  expect(conclusion).toHaveTextContent("候选负载证据未记录");
  expect(conclusion).not.toHaveTextContent("可以直接比较");
});
it("uses server deltas and difference-only decisions without calculating from values or load flags", () => {
  show({
    ...response,
    directly_comparable: false,
    load_qualified: [false, false],
    metrics: [
      {
        metric: "e2e",
        statistic: "p99",
        window: "overall",
        unit: "s",
        baseline: 0,
        candidate: 9,
        delta: 7,
        relative_delta: null,
        decision: "difference_only",
        reason: null,
        max_regression_ratio: null,
      },
    ],
  });
  const table = screen.getByRole("table", { name: "时延对比" });
  expect(within(table).getByTitle("7 s")).toHaveTextContent("7,000");
  expect(table).toHaveTextContent("仅展示差异（未设阈值）");
  expect(table).toHaveTextContent("未知");
  expect(table).not.toHaveTextContent("退化未超过上限");
});
