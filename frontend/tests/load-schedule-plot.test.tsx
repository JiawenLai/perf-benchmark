import { cleanup, render } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import Plot from "../src/Plot";
afterEach(cleanup);
it("distinguishes planned load from measured load with shared time and phase regions", () => {
  const { container } = render(
    <Plot
      identity="load"
      title="负载"
      rows={[
        {
          time: 1000,
          value: 1,
          availability: "available",
          series: "目标计划",
          series_kind: "planned",
          unit: "requests",
        },
        {
          time: 3000,
          value: 8,
          availability: "available",
          series: "目标计划",
          series_kind: "planned",
          unit: "requests",
        },
        {
          time: 2000,
          value: 2.4,
          availability: "available",
          series: "实际并发",
          unit: "requests",
        },
      ]}
      observation={{ from: 1000, to: 5000, at: 2000 }}
      timeRegions={[
        { from: 1000, to: 3000, label: "爬坡", color: "var(--chart-1)" },
        { from: 3000, to: 5000, label: "保持", color: "var(--chart-2)" },
      ]}
    />,
  );
  const paths = container.querySelectorAll(".d3-line");
  expect(paths[0].getAttribute("stroke-dasharray")).toBe("5 4");
  expect(paths[1].getAttribute("stroke-dasharray")).toBeNull();
  expect(container.querySelector("svg")?.textContent).toContain("爬坡");
  expect(container.querySelector("svg")?.textContent).toContain("保持");
  expect(
    container
      .querySelector('[role="application"]')
      ?.getAttribute("data-domain"),
  ).toBe("[1000,5000]");
});
