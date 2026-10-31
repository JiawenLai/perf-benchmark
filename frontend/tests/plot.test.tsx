import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import Plot from "../src/Plot";
afterEach(cleanup);
it("preserves unavailable reasons and does not fabricate axes or zero values", () => {
  const view = render(<Plot rows={[]} title="TTFT" identity="a" />);
  expect(screen.getByRole("status").textContent).toContain("所选时段内还没有");
  view.rerender(
    <Plot
      rows={[
        {
          availability: "unavailable",
          reason: "usage_not_reported",
          time: 100,
          value: 0,
        },
      ]}
      title="TTFT"
      identity="b"
    />,
  );
  expect(screen.getByRole("status").textContent).toContain(
    "服务未返回 token 用量",
  );
  expect(view.container.querySelector("svg")).toBeNull();
});
it("keeps observed zero and missing neighbour distinct", () => {
  const { container } = render(
    <Plot
      rows={[
        { series: "x", availability: "available", time: 100, value: 0 },
        { series: "x", availability: "unavailable", time: 200, value: 8 },
      ]}
      title="TTFT"
      identity="a"
    />,
  );
  expect(container.querySelectorAll(".d3-point")).toHaveLength(1);
  expect(screen.getByText("仅有一个采样时刻，暂时无法观察趋势。")).toBeTruthy();
});
it("keeps view bounds on polling and calls the latest range listener", () => {
  const first = vi.fn(),
    latest = vi.fn();
  const rows = [
    { series: "x", availability: "available", time: 10000, value: 1 },
    { series: "x", availability: "available", time: 20000, value: 2 },
  ];
  const view = render(
    <Plot rows={rows} title="TTFT" identity="a" onRange={first} />,
  );
  fireEvent.click(screen.getByRole("button", { name: "放大" }));
  expect(first).toHaveBeenCalledWith(12500, 17500);
  view.rerender(
    <Plot
      rows={[
        ...rows,
        { series: "x", availability: "available", time: 30000, value: 3 },
      ]}
      title="TTFT"
      identity="a"
      onRange={latest}
    />,
  );
  expect(screen.getByRole("application").getAttribute("data-domain")).toBe(
    "[12500,17500]",
  );
  fireEvent.click(screen.getByRole("button", { name: "重置视图" }));
  expect(latest).toHaveBeenCalledWith(10000, 30000);
});
it("updates the observation cursor independently of the fixed window", () => {
  const rows = [
    { series: "x", availability: "available", time: 1000, value: 1 },
  ];
  const view = render(
    <Plot
      rows={rows}
      title="TTFT"
      identity="a"
      observation={{ from: 0, to: 2000, at: 1000 }}
    />,
  );
  const domain = screen.getByRole("application").getAttribute("data-domain");
  view.rerender(
    <Plot
      rows={rows}
      title="TTFT"
      identity="a"
      observation={{ from: 0, to: 2000, at: 1500 }}
    />,
  );
  expect(screen.getByRole("application").getAttribute("data-domain")).toBe(
    domain,
  );
  expect(view.container.querySelector(".d3-cursor")).toBeTruthy();
});
it("rounds time zoom outward to integer milliseconds accepted by the API", () => {
  const change = vi.fn();
  render(
    <Plot
      rows={[
        { series: "a", availability: "available", time: 1001, value: 1 },
        { series: "a", availability: "available", time: 1010, value: 2 },
      ]}
      title="TTFT"
      identity="round"
      onRange={change}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "放大" }));
  expect(change).toHaveBeenCalledWith(1003, 1008);
});
it("shows a shared cursor on completed trials without a live observation", () => {
  const { container } = render(
    <Plot
      rows={[
        { series: "a", availability: "available", time: 1000, value: 1 },
        { series: "a", availability: "available", time: 2000, value: 2 },
      ]}
      title="TTFT"
      identity="completed"
      cursor={1500}
    />,
  );
  expect(
    Number(container.querySelector(".d3-cursor")?.getAttribute("x1")),
  ).toBe(281);
});
