import { afterEach, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import MetricPicker from "../src/MetricPicker";

afterEach(cleanup);
const options = [
  "ttft",
  "workload_rps",
  "e2e",
  ...Array.from({ length: 15 }, (_, i) => `metric_${i}`),
];

it("filters identifiers and translated names without changing the selection", () => {
  const change = vi.fn();
  render(<MetricPicker value="ttft" options={options} onChange={change} />);
  const search = screen.getByRole("searchbox");
  fireEvent.change(search, { target: { value: "  WORKLOAD_RPS  " } });
  const select = screen.getByRole("combobox", { name: "指标" });
  expect(within(select).getAllByRole("option")).toHaveLength(2);
  expect(select).toHaveValue("ttft");
  expect(change).not.toHaveBeenCalled();
  fireEvent.change(search, { target: { value: "不存在" } });
  expect(screen.getByRole("status")).toHaveTextContent(
    "没有匹配项，保留当前选择",
  );
  expect(select).toHaveValue("ttft");
  fireEvent.click(screen.getByRole("button", { name: "清除搜索" }));
  expect(within(select).getAllByRole("option")).toHaveLength(options.length);
  fireEvent.change(select, { target: { value: "e2e" } });
  expect(change).toHaveBeenCalledWith("e2e");
});

it("keeps unavailable metrics explicit and disables an empty catalog", () => {
  render(
    <MetricPicker
      value="ttft"
      options={[]}
      onChange={vi.fn()}
      missing="正在读取"
    />,
  );
  expect(screen.getByRole("combobox")).toBeDisabled();
  expect(screen.getByRole("option")).toHaveTextContent("正在读取");
  expect(screen.queryByRole("searchbox")).not.toBeInTheDocument();
});
