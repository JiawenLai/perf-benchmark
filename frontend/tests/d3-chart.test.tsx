import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import D3Chart from "../src/D3Chart";
import {
  numericDomain,
  samplesByX,
  type ChartSeries,
} from "../src/chart-model";
afterEach(cleanup);
const series: ChartSeries[] = [
  {
    id: "p95",
    label: "P95",
    points: [
      { x: 4, y: 0, id: "a" },
      { x: 8, y: null, id: "b" },
      { x: 16, y: 25, id: "c" },
    ],
  },
];
it("keeps real zero, missing samples and single-point domains distinct", () => {
  expect(numericDomain([1000], true)).toEqual([-4000, 6000]);
  expect(samplesByX(series).get(8)?.[0].point.y).toBeNull();
  const { container } = render(
    <D3Chart
      series={series}
      title="延迟"
      identity="test"
      xLabel="并发"
      yLabel="ms"
    />,
  );
  expect(container.querySelectorAll(".d3-point")).toHaveLength(2);
  expect(
    container.querySelector(".d3-line")?.getAttribute("d")?.match(/M/g),
  ).toHaveLength(2);
});
it("renders a day of exact line points with bounded markers and a gap", () => {
  const points = Array.from({ length: 8641 }, (_, index) => ({
    x: index * 10000,
    y: index === 123 ? null : index % 17,
    id: String(index),
  }));
  const { container } = render(
    <D3Chart
      identity="day"
      title="24h"
      xType="time"
      series={[{ id: "day", label: "day", points }]}
    />,
  );
  expect(container.querySelectorAll(".d3-point").length).toBeLessThan(20);
  const line = container.querySelector(".d3-line")?.getAttribute("d");
  expect(line?.match(/[ML]/g)).toHaveLength(8640);
  expect(line?.match(/M/g)).toHaveLength(2);
  expect(
    samplesByX([{ id: "day", label: "day", points }]).get(1240000)?.[0].point.y,
  ).toBe(5);
});
it("selects a point with keyboard and preserves zoom while values refresh", () => {
  const select = vi.fn();
  const view = render(
    <D3Chart series={series} title="延迟" identity="test" onSelect={select} />,
  );
  const chart = screen.getByRole("application", { name: "延迟图表" });
  fireEvent.keyDown(chart, { key: "ArrowRight" });
  fireEvent.keyDown(chart, { key: "Enter" });
  expect(select).toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "放大" }));
  const domain = chart.getAttribute("data-domain");
  view.rerender(
    <D3Chart
      series={[
        { ...series[0], points: [...series[0].points, { x: 32, y: 30 }] },
      ]}
      title="延迟"
      identity="test"
      onSelect={select}
    />,
  );
  expect(chart.getAttribute("data-domain")).toBe(domain);
  fireEvent.click(screen.getByRole("button", { name: "重置视图" }));
  expect(chart.getAttribute("data-domain")).not.toBe(domain);
});
it("shows read-only values and links the crosshair at the actual sampled load", () => {
  const onSelect = vi.fn();
  function LinkedCharts() {
    const [cursor, setCursor] = useState<number | null>(null);
    return (
      <>
        <D3Chart
          series={series}
          title="TTFT"
          identity="ttft"
          xLabel="目标并发（请求）"
          yLabel="ms"
          onCursor={setCursor}
          onSelect={onSelect}
        />
        <D3Chart series={series} title="TPOT" identity="tpot" cursor={cursor} />
      </>
    );
  }
  render(<LinkedCharts />);
  const chart = screen.getByRole("application", { name: "TTFT图表" });
  const peer = screen.getByRole("application", { name: "TPOT图表" });
  const surface = chart.querySelector(".d3-interaction")!;
  fireEvent(
    surface,
    new MouseEvent("pointermove", { bubbles: true, clientX: 20, clientY: 30 }),
  );
  const tooltip = within(chart).getByRole("tooltip");
  expect(within(tooltip).queryByRole("button")).toBeNull();
  expect(tooltip.textContent).toContain("目标并发（请求）");
  expect(tooltip.textContent).toContain("0.00 ms");
  expect(within(peer).queryByRole("tooltip")).toBeNull();
  for (const canvas of [chart, peer]) {
    expect(canvas.querySelector(".d3-cursor")?.getAttribute("x1")).toBe("0");
  }

  fireEvent.click(surface, { clientX: 20, clientY: 30 });
  expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ id: "a" }));
  fireEvent.pointerLeave(surface);
  expect(screen.queryByRole("tooltip")).toBeNull();
  expect(peer.querySelector(".d3-cursor")).toBeNull();
});
it("does not mix values from different samples in one tooltip", () => {
  render(
    <D3Chart
      title="Sparse"
      identity="sparse"
      series={[
        ...series,
        { id: "mean", label: "均值", points: [{ x: 6, y: 19 }] },
      ]}
    />,
  );
  const chart = screen.getByRole("application");
  const surface = chart.querySelector(".d3-interaction")!;
  fireEvent(
    surface,
    new MouseEvent("pointermove", { bubbles: true, clientX: 187, clientY: 30 }),
  );
  const tooltip = screen.getByRole("tooltip");
  expect(tooltip.textContent).toContain("8.00");
  expect(tooltip.textContent).toContain("不可用");
  expect(tooltip.textContent).not.toContain("19.00");
});
it("shows shared sample details once and retains series-specific missing reasons", () => {
  const detail = ["并发 8", "来源 standard", "正式结果"];
  render(
    <D3Chart
      title="Latency"
      identity="latency-details"
      yLabel="ms"
      series={[
        { id: "mean", label: "均值", points: [{ x: 8, y: 20, detail }] },
        {
          id: "p90",
          label: "P90",
          points: [{ x: 8, y: null, detail: [...detail, "样本不足"] }],
        },
        {
          id: "p99",
          label: "P99",
          points: [{ x: 8, y: null, detail: [...detail, "指标未记录"] }],
        },
      ]}
    />,
  );
  const chart = screen.getByRole("application");
  fireEvent.keyDown(chart, { key: "ArrowRight" });
  const tooltip = screen.getByRole("tooltip");
  expect(tooltip.textContent?.match(/来源 standard/g)).toHaveLength(1);
  expect(tooltip.textContent).toContain("20.00 ms");
  expect(tooltip.textContent).toContain("样本不足");
  expect(tooltip.textContent).toContain("指标未记录");
});
it("preserves negative domains and selects distinct trials at repeated load values", () => {
  expect(numericDomain([-10])).toEqual([-11, -9]);
  const onSelect = vi.fn();
  render(
    <D3Chart
      identity="repeated"
      title="Repeats"
      onSelect={onSelect}
      series={[
        {
          id: "v",
          label: "value",
          points: [
            { x: 8, y: 10, id: "a" },
            { x: 8, y: 50, id: "b" },
          ],
        },
      ]}
    />,
  );
  const chart = screen.getByRole("application");
  fireEvent.keyDown(chart, { key: "ArrowRight" });
  fireEvent.keyDown(chart, { key: "ArrowRight" });
  fireEvent.keyDown(chart, { key: "Enter" });
  expect(onSelect).toHaveBeenLastCalledWith(
    expect.objectContaining({ id: "b" }),
  );
  const surface = chart.querySelector(".d3-interaction")!;
  fireEvent.click(surface, { clientX: 281, clientY: 20 });
  expect(onSelect).toHaveBeenLastCalledWith(
    expect.objectContaining({ id: "b" }),
  );
  fireEvent.click(surface, { clientX: 281, clientY: 166 });
  expect(onSelect).toHaveBeenLastCalledWith(
    expect.objectContaining({ id: "a" }),
  );
});
it.each([false, true])(
  "emphasizes the selected trial's SVG bars without changing geometry (stacked=%s)",
  (stacked) => {
    const bars: ChartSeries[] = [
      {
        id: "success",
        label: "成功",
        kind: "bar",
        points: [
          { x: "A", y: 0, id: "a", label: "Trial A" },
          { x: "B", y: 5, id: "b", label: "Trial B" },
        ],
      },
      {
        id: "failure",
        label: "失败",
        kind: "bar",
        points: [
          { x: "A", y: 3, id: "a", label: "Trial A" },
          { x: "B", y: 2, id: "b", label: "Trial B" },
        ],
      },
    ];
    const props = {
      identity: "bar-selection",
      title: "请求结果",
      xType: "category" as const,
      series: bars,
      stacked,
    };
    const view = render(<D3Chart {...props} />);
    const rectangles = () => [
      ...view.container.querySelectorAll<SVGRectElement>("rect.d3-point"),
    ];
    const geometry = () =>
      rectangles().map((bar) =>
        ["x", "y", "width", "height"].map((attr) => bar.getAttribute(attr)),
      );
    const baseline = geometry();
    expect(rectangles()).toHaveLength(4);
    expect(rectangles()[0].getAttribute("data-point-y")).toBe("0");
    expect(rectangles()[0].getAttribute("height")).toBe("1");

    view.rerender(<D3Chart {...props} selected="b" />);
    for (const bar of rectangles()) {
      const isSelected = bar.getAttribute("data-point-id") === "b";
      expect(bar.getAttribute("opacity")).toBe(isSelected ? "1" : "0.48");
      expect(bar.getAttribute("stroke-width")).toBe(isSelected ? "2" : "0");
      expect(bar.getAttribute("stroke")).toBe(
        isSelected ? "var(--chart-ink)" : null,
      );
      expect(bar.getAttribute("aria-current")).toBe(isSelected ? "true" : null);
      expect(bar.querySelector("title")?.textContent?.includes("已选中")).toBe(
        isSelected,
      );
    }
    expect(geometry()).toEqual(baseline);

    view.rerender(<D3Chart {...props} />);
    for (const bar of rectangles()) {
      expect(bar.getAttribute("opacity")).toBe("1");
      expect(bar.getAttribute("stroke-width")).toBe("0");
      expect(bar.getAttribute("stroke")).toBeNull();
      expect(bar.getAttribute("aria-current")).toBeNull();
      expect(bar.querySelector("title")?.textContent).not.toContain("已选中");
    }
    expect(geometry()).toEqual(baseline);
  },
);
