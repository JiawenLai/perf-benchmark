import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import Plot from "../src/Plot";

const graphs = vi.hoisted(
  () =>
    [] as {
      data: Record<string, unknown>[];
      layout: Record<string, unknown>;
    }[],
);
vi.mock("../src/PlotlyGraph", () => ({
  default: (props: (typeof graphs)[number]) => {
    graphs.push(props);
    return <div data-testid="graph" />;
  },
}));
afterEach(() => {
  cleanup();
  graphs.length = 0;
});

it("distinguishes planned load from measured load and marks ramp and hold on the same time axis", () => {
  render(
    <Plot
      identity="load"
      title="请求在途与目标并发"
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
      playhead={{
        from: 1000,
        to: 5000,
        at: 2000,
        mode: "live",
        playing: false,
      }}
      timeRegions={[
        { from: 1000, to: 3000, label: "爬坡", color: "rgba(239,212,77,.07)" },
        { from: 3000, to: 5000, label: "保持", color: "rgba(114,233,150,.07)" },
      ]}
    />,
  );
  expect(screen.getByTestId("graph")).toBeTruthy();
  const { data, layout } = graphs.at(-1)!;
  expect(data[0].line).toEqual({ dash: "dash" });
  expect(data[1].line).toEqual({ dash: "solid" });
  expect(layout.shapes).toMatchObject([
    {
      x0: new Date(1000).toISOString(),
      x1: new Date(3000).toISOString(),
      layer: "below",
    },
    {
      x0: new Date(3000).toISOString(),
      x1: new Date(5000).toISOString(),
      layer: "below",
    },
    {
      type: "line",
      x0: new Date(2000).toISOString(),
      x1: new Date(2000).toISOString(),
      layer: "above",
    },
  ]);
  expect(layout.annotations).toMatchObject([
    { text: "爬坡" },
    { text: "保持" },
  ]);
  expect(layout.legend).toMatchObject({ y: 1.16 });
  expect(document.querySelector(".plot-time-cursor")).toBeNull();
});
