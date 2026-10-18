import { Suspense } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import Plot from "../src/Plot";
import RunScene from "../src/RunScene";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { Row } from "../src/api";

const graphRenders = vi.hoisted(
  () =>
    [] as {
      data: unknown;
      layout: unknown;
      config: unknown;
      onRelayout: (event: Record<string, unknown>) => void;
    }[],
);

vi.mock("react-plotly.js/factory", () => ({
  default: () => (props: (typeof graphRenders)[number]) => {
    graphRenders.push(props);
    return (
      <div
        data-testid="plotly-graph"
        data-layout={JSON.stringify(props.layout)}
      >
        {JSON.stringify(props.data)}
      </div>
    );
  },
}));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  graphRenders.length = 0;
});

describe("truthful empty chart presentation", () => {
  it("does not mount Plotly axes for empty or entirely unavailable series and preserves the backend reason", () => {
    const view = render(
      <Plot rows={[]} title="workload_rps" identity="empty" />,
    );
    expect(screen.getByRole("status").textContent).toContain(
      "所选时段内还没有这项指标的数据。",
    );
    expect(document.head.querySelector("script[src]")).toBeNull();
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
        title="output_tokens"
        identity="unavailable"
      />,
    );
    expect(screen.getByRole("status").textContent).toContain(
      "此指标没有可用数值。",
    );
    expect(screen.getByRole("status").textContent).toContain(
      "服务未返回 token 用量",
    );
    expect(
      screen.getByText("服务未返回 token 用量").getAttribute("title"),
    ).toBe("usage_not_reported");
    expect(screen.queryByTestId("plotly-graph")).toBeNull();
    expect(document.head.querySelector("script[src]")).toBeNull();
    view.rerender(
      <Plot
        comparison
        rows={[
          { baseline: null, candidate: null, reason: "metric_unavailable" },
        ]}
        title="comparison"
        identity="comparison-empty"
      />,
    );
    expect(screen.getByRole("status").textContent).toContain(
      "所选范围没有此指标",
    );
    expect(screen.queryByTestId("plotly-graph")).toBeNull();
  });

  it("keeps an observed zero as a plotted value and keeps an unavailable neighbour as a gap", async () => {
    vi.stubGlobal("Plotly", {});
    render(
      <Suspense fallback={<div>加载图表</div>}>
        <Plot
          rows={[
            { series: "x", availability: "available", time: 100, value: 0 },
            { series: "x", availability: "unavailable", time: 200, value: 8 },
          ]}
          title="observed zero"
          identity="zero"
        />
      </Suspense>,
    );
    await waitFor(() =>
      expect(document.head.querySelector("script[src]")).not.toBeNull(),
    );
    fireEvent.load(document.head.querySelector("script[src]")!);
    const graph = await screen.findByTestId("plotly-graph");
    expect(JSON.parse(graph.textContent!)[0].y).toEqual([0, null]);
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("shows a readable time context for one observed instant without inventing samples or a negative latency scale", async () => {
    vi.stubGlobal("Plotly", {});
    render(
      <Suspense fallback={<div>加载图表</div>}>
        <Plot
          rows={[
            {
              series: "ttft",
              availability: "available",
              time: 1790639999000,
              value: 0.05,
              unit: "s",
            },
          ]}
          title="single observed latency"
          identity="single"
        />
      </Suspense>,
    );
    const script = document.head.querySelector("script[src]");
    if (script) fireEvent.load(script);
    const graph = await screen.findByTestId("plotly-graph");
    const data = JSON.parse(graph.textContent!);
    const layout = JSON.parse(graph.getAttribute("data-layout")!);
    expect(data[0].x).toEqual(["2026-09-28T23:59:59.000Z"]);
    expect(data[0].y).toEqual([0.05]);
    expect(layout.xaxis.range).toEqual([
      "2026-09-28T23:59:54.000Z",
      "2026-09-29T00:00:04.000Z",
    ]);
    expect(layout.yaxis.rangemode).toBe("tozero");
    expect(
      screen.getByText("仅有一个采样时刻，暂时无法观察趋势。"),
    ).toBeTruthy();
  });

  it("retains unchanged figures during request selection and uses the latest range callback", async () => {
    vi.stubGlobal("Plotly", {});
    const rows = [
      {
        series: "ttft",
        scope_id: "trial",
        statistic: "p99",
        availability: "available",
        time: 1790639999000,
        value: 0.05,
        unit: "s",
      },
    ];
    const scopeLabels = { trial: "真实轮次" };
    const firstRange = vi.fn();
    const latestRange = vi.fn();
    const view = render(
      <Suspense fallback={<div>加载图表</div>}>
        <Plot
          rows={rows}
          scopeLabels={scopeLabels}
          title="TTFT"
          identity="trial"
          onRange={firstRange}
        />
      </Suspense>,
    );
    const script = document.head.querySelector("script[src]");
    if (script) fireEvent.load(script);
    await screen.findByTestId("plotly-graph");
    const first = graphRenders.at(-1)!;
    view.rerender(
      <Suspense fallback={<div>加载图表</div>}>
        <Plot
          rows={rows}
          scopeLabels={scopeLabels}
          title="TTFT"
          identity="trial"
          onRange={latestRange}
        />
      </Suspense>,
    );
    const unchanged = graphRenders.at(-1)!;
    expect(unchanged.data).toBe(first.data);
    expect(unchanged.layout).toBe(first.layout);
    expect(unchanged.config).toBe(first.config);
    expect(unchanged.onRelayout).toBe(first.onRelayout);
    first.onRelayout({
      "xaxis.range": ["2026-09-28 23:59:58.000", "2026-09-29 00:00:00.000"],
    });
    expect(firstRange).not.toHaveBeenCalled();
    expect(latestRange).toHaveBeenCalledWith(1790639998000, 1790640000000);

    view.rerender(
      <Suspense fallback={<div>加载图表</div>}>
        <Plot
          rows={[{ ...rows[0], value: 0.09 }]}
          scopeLabels={scopeLabels}
          title="TTFT"
          identity="trial"
          onRange={latestRange}
        />
      </Suspense>,
    );
    expect(graphRenders.at(-1)!.data).not.toBe(first.data);
    expect(
      JSON.parse(screen.getByTestId("plotly-graph").textContent!)[0].y,
    ).toEqual([0.09]);
  });
  it("moves the shared cursor without rendering Plotly again and preserves its fixed time window", async () => {
    vi.stubGlobal("Plotly", {});
    const rows = [
      {
        series: "ttft",
        scope_id: "trial",
        statistic: "p99",
        availability: "available",
        time: 100,
        value: 10,
        unit: "ms",
      },
    ];
    const head = {
      mode: "replay" as const,
      at: 100,
      from: 0,
      to: 1000,
      playing: true,
    };
    const view = render(
      <Suspense fallback={<div>加载图表</div>}>
        <Plot
          rows={rows}
          title="TTFT"
          identity="cursor"
          height={195}
          playhead={head}
        />
      </Suspense>,
    );
    const script = document.head.querySelector("script[src]");
    if (script) fireEvent.load(script);
    const graph = await screen.findByTestId("plotly-graph");
    const count = graphRenders.length;
    expect(
      screen.queryByText("仅有一个采样时刻，暂时无法观察趋势。"),
    ).toBeNull();
    expect(JSON.parse(graph.getAttribute("data-layout")!).xaxis.range).toEqual([
      "1970-01-01T00:00:00.000Z",
      "1970-01-01T00:00:01.000Z",
    ]);
    view.rerender(
      <Suspense fallback={<div>加载图表</div>}>
        <Plot
          rows={rows}
          title="TTFT"
          identity="cursor"
          height={195}
          playhead={{ ...head, at: 200 }}
        />
      </Suspense>,
    );
    expect(graphRenders).toHaveLength(count);
    expect(
      view.container.querySelector<HTMLElement>(".plot-time-cursor")?.style
        .transform,
    ).toBe("translateX(20%)");
    view.rerender(
      <Suspense fallback={<div>加载图表</div>}>
        <Plot
          rows={rows}
          title="TTFT"
          identity="cursor"
          height={195}
          playhead={{ ...head, at: 400, playing: false }}
        />
      </Suspense>,
    );
    expect(graphRenders).toHaveLength(count);
    expect(
      view.container
        .querySelector(".plot-time-cursor")
        ?.getAttribute("data-playing"),
    ).toBe("false");
  });

  it("retains live scene figures across unchanged polling updates and refreshes changed trial labels", async () => {
    vi.stubGlobal("Plotly", {});
    vi.stubGlobal(
      "IntersectionObserver",
      class {
        constructor(private callback: IntersectionObserverCallback) {}
        observe(target: Element) {
          this.callback(
            [{ isIntersecting: true, target } as IntersectionObserverEntry],
            this as unknown as IntersectionObserver,
          );
        }
        disconnect() {}
      },
    );
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: URL) => {
        const metric = url.searchParams.get("metric");
        return new Response(
          JSON.stringify({
            items: [
              {
                metric,
                series: metric,
                scope_id: "trial",
                statistic: "value",
                availability: "available",
                time: 10000,
                end_time: 20000,
                value: 10,
                unit: "ms",
              },
            ],
          }),
        );
      }),
    );
    const client = new QueryClient({
      defaultOptions: {
        queries: { retry: false, staleTime: Infinity, gcTime: Infinity },
      },
    });
    const trials: Row[] = [{ trial_id: "trial", name: "原始轮次" }];
    const params = new URLSearchParams();
    const scene = (items: Row[], updatedAt: number) => (
      <QueryClientProvider client={client}>
        <RunScene
          id="run"
          run={{ status: "running", succeeded_turns: updatedAt }}
          trials={items}
          metrics={[]}
          updatedAt={updatedAt}
          stale={false}
          params={params}
          onTrial={vi.fn()}
          onDiagnostic={vi.fn()}
          metricControls={null}
          timeControls={null}
        />
      </QueryClientProvider>
    );
    const view = render(scene(trials, 1));
    await waitFor(() =>
      expect(document.head.querySelector("script[src]")).not.toBeNull(),
    );
    fireEvent.load(document.head.querySelector("script[src]")!);
    await waitFor(() =>
      expect(screen.getAllByTestId("plotly-graph")).toHaveLength(6),
    );
    const count = graphRenders.length;
    view.rerender(scene(trials, 2));
    expect(graphRenders).toHaveLength(count);

    view.rerender(scene([{ ...trials[0], name: "更新轮次" }], 3));
    expect(graphRenders.length).toBeGreaterThan(count);
    for (const graph of screen.getAllByTestId("plotly-graph")) {
      expect(JSON.parse(graph.textContent!)[0].name).toContain("更新轮次");
    }
    view.unmount();
    client.clear();
  });
});
