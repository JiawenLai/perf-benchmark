import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import DeskDiagnostics from "../src/DeskDiagnostics";
import ResourceMonitor, { type MonitorDocument } from "../src/ResourceMonitor";

let visibility: (visible: boolean) => void;
const clients: QueryClient[] = [];
beforeEach(() => {
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(callback: (entries: { isIntersecting: boolean }[]) => void) {
        visibility = (visible) => callback([{ isIntersecting: visible }]);
      }
      observe() {}
      disconnect() {}
    },
  );
});
afterEach(() => {
  cleanup();
  clients.forEach((client) => client.clear());
  clients.length = 0;
  vi.unstubAllGlobals();
});

const topData = {
  items: [
    {
      turn_id: "slow-turn",
      request: "Trial 2 / Session 20 / Turn 1",
      status: "succeeded",
      input_tokens: 50,
      output_tokens: 5,
      metrics: [
        {
          metric: "ttft",
          statistic: "value",
          value: 0.125,
          unit: "s",
          availability: "available",
        },
        {
          metric: "tpot",
          statistic: "value",
          value: 10,
          unit: "ms",
          availability: "available",
        },
        {
          metric: "e2e",
          statistic: "value",
          value: 2,
          unit: "s",
          availability: "available",
        },
        {
          metric: "itl",
          statistic: "am",
          value: null,
          unit: "ms",
          availability: "unavailable",
          reason: "insufficient_output_events",
        },
      ],
    },
  ],
};
const monitorData: MonitorDocument = {
  from_ms: 100,
  to_ms: 200,
  step_ms: 100,
  evaluation_count: 2,
  items: [
    {
      group: "client",
      name: "工具自身",
      state: "available",
      series: [
        {
          series_id: "host-rss",
          metric: "rss_bytes",
          name: "RSS",
          value: 1048576,
          unit: "bytes",
          labels: { process: "host" },
          identity: { process: "host", metric: "rss_bytes" },
          state: "fresh",
          reason: null,
          sample_time_basis: "collector_sample",
          max_age_ms: 4000,
          last_observation: {
            value: 1048576,
            sample_at_ms: 200,
            evaluated_at_ms: 200,
          },
          points: [
            {
              evaluated_at_ms: 100,
              value: 0,
              sample_at_ms: 100,
              availability: "available",
              reason: null,
              state: "fresh",
            },
            {
              evaluated_at_ms: 200,
              value: 1048576,
              sample_at_ms: 200,
              availability: "available",
              reason: null,
              state: "fresh",
            },
          ],
        },
        {
          series_id: "host-loop-lag",
          metric: "loop_lag_seconds",
          name: "事件循环延迟",
          value: null,
          unit: "s",
          labels: { process: "host" },
          identity: { process: "host", metric: "loop_lag_seconds" },
          state: "stale",
          reason: "stale",
          sample_time_basis: "prometheus_sample",
          max_age_ms: 50,
          last_observation: {
            value: 0.004,
            sample_at_ms: 100,
            evaluated_at_ms: 100,
          },
          points: [
            {
              evaluated_at_ms: 100,
              value: 0.004,
              sample_at_ms: 100,
              availability: "available",
              reason: null,
              state: "fresh",
            },
            {
              evaluated_at_ms: 200,
              value: null,
              sample_at_ms: 100,
              availability: "unavailable",
              reason: "stale",
              state: "stale",
            },
          ],
        },
      ],
    },
    {
      group: "service",
      name: "推理服务",
      state: "backend_unreachable",
      series: [],
    },
    { group: "gpu", name: "GPU", state: "expired", series: [] },
  ],
};

function setup(
  fetch: ReturnType<typeof vi.fn>,
  query = "trial=trial&from=100&to=200",
) {
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  clients.push(client);
  const content = (query: string) => (
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <DeskDiagnostics
          id="run"
          params={new URLSearchParams(query)}
          activity={<div data-testid="activity-chart">辅助活动图</div>}
        />
      </MemoryRouter>
    </QueryClientProvider>
  );
  const view = render(content(query));
  return {
    ...view,
    client,
    scope: (query: string) => view.rerender(content(query)),
  };
}
const response = (data: object) => new Response(JSON.stringify(data));

describe("Desk diagnostics", () => {
  it.each([true, false])(
    "shows the tool total once per source and metric (compact=%s)",
    async (compact) => {
      const data = structuredClone(monitorData);
      const base = data.items[0].series[0];
      const series = ["cpu_percent", "rss_bytes"].flatMap((metric) =>
        ["workers", "benchmark", "observer", "benchmark_total"].map(
          (process) => ({
            ...base,
            metric,
            name: metric === "rss_bytes" ? "RSS" : "CPU",
            series_id: metric + process,
            labels: { instance: "host", process },
            identity: { instance: "host", process, metric },
          }),
        ),
      );
      // A second source only reported its main process.
      data.items[0].series = [
        ...series,
        {
          ...series[1],
          series_id: "other",
          labels: { instance: "other", process: "benchmark" },
          identity: {
            instance: "other",
            process: "benchmark",
            metric: "cpu_percent",
          },
        },
      ];
      vi.stubGlobal(
        "fetch",
        vi.fn(async () => response(data)),
      );
      const client = new QueryClient({
        defaultOptions: { queries: { retry: false } },
      });
      clients.push(client);
      const { container } = render(
        <QueryClientProvider client={client}>
          <MemoryRouter>
            <ResourceMonitor
              id="run"
              params={new URLSearchParams()}
              compact={compact}
              group="client"
            />
          </MemoryRouter>
        </QueryClientProvider>,
      );
      await screen.findByText("压测合计 · RSS");
      const rows = () =>
        Array.from(
          container.querySelectorAll(
            ".desk-resource-row .desk-resource-name > span",
          ),
          (e) => e.textContent,
        );
      expect(rows().sort()).toEqual(
        ["压测合计 · CPU", "压测主进程 · CPU", "压测合计 · RSS"].sort(),
      );
      if (!compact) {
        fireEvent.click(screen.getByText(/更多指标与覆盖详情/));
        await screen.findByText("观测进程 · RSS");
        expect(rows()).toHaveLength(9);
        expect(rows()).toContain("压测子进程 · RSS");
      }
    },
  );
  it("groups only explicitly unconfigured monitors and preserves each scoped entry", async () => {
    const fetch = vi.fn(async (url: URL) =>
      response(
        url.pathname.endsWith("/request-top")
          ? topData
          : {
              items: ["service", "gpu", "client"].map((group) => ({
                group,
                state: "not_configured",
                series: [],
              })),
            },
      ),
    );
    setup(fetch);
    expect(screen.queryByRole("group", { name: "监控采集未配置" })).toBeNull();
    act(() => visibility(true));
    const summary = await screen.findByRole("group", {
      name: "监控采集未配置",
    });
    expect(within(summary).getAllByText("未配置采集")).toHaveLength(3);
    expect(
      screen
        .getByRole("link", { name: "为后续测试设置监控" })
        .getAttribute("href"),
    ).toBe("/settings?tab=monitoring");
    for (const [name, section] of [
      ["推理服务", "service"],
      ["GPU / NPU", "gpu"],
      ["工具自身", "client"],
    ]) {
      const panel = within(summary).getByRole("region", {
        name: `${name}监控`,
      });
      const link = within(panel).getByRole("link", { name: "展开 ↗" });
      const target = new URL(link.getAttribute("href")!, "http://test");
      expect(target.pathname).toBe("/runs/run/diagnostics");
      expect(Object.fromEntries(target.searchParams)).toEqual({
        trial: "trial",
        from: "100",
        to: "200",
        section,
      });
    }
    expect(within(summary).queryByText(/末五分钟/)).toBeNull();
  });

  it("takes one visible Top snapshot, excludes it from Run active refresh, and preserves scope on deep links", async () => {
    const fetch = vi.fn(async (url: URL) =>
      response(url.pathname.endsWith("/request-top") ? topData : monitorData),
    );
    const view = setup(fetch);
    expect(fetch).not.toHaveBeenCalled();
    act(() => visibility(true));
    await screen.findByRole("list", { name: "所选范围 E2E 最慢请求" });
    expect(screen.getByText("2,000.00 ms")).toBeTruthy();
    expect(screen.getByText("1.00 MiB")).toBeTruthy();
    expect(screen.getByText(/上次观测 4.00 ms/)).toBeTruthy();
    expect(
      screen.getByText("无法连接 Prometheus，暂时无法读取监控样本"),
    ).toBeTruthy();
    expect(screen.getByText("超出七天诊断保留期")).toBeTruthy();
    expect(screen.queryByRole("group", { name: "监控采集未配置" })).toBeNull();
    const link = screen.getByRole("link", {
      name: /Trial 2 \/ Session 20 \/ Turn 1/,
    });
    expect(link.getAttribute("title")).toContain("TTFT: 125.00 ms");
    expect(link.getAttribute("title")).toContain("缓存 token: —");
    expect(screen.queryByRole("table")).toBeNull();
    const target = new URL(link.getAttribute("href")!, "http://test");
    expect(target.pathname).toBe("/runs/run/requests");
    expect(Object.fromEntries(target.searchParams)).toMatchObject({
      trial: "trial",
      from: "100",
      to: "200",
      selected_turn: "slow-turn",
    });
    const topReads = () =>
      fetch.mock.calls.filter(([url]) => url.pathname.endsWith("/request-top"))
        .length;
    expect(topReads()).toBe(1);
    await act(() => view.client.refetchQueries({ type: "active" }));
    expect(topReads()).toBe(1);
    expect(
      fetch.mock.calls.filter(([url]) => url.pathname.endsWith("/monitor")),
    ).toHaveLength(2);
    act(() => visibility(false));
    act(() => visibility(true));
    expect(topReads()).toBe(1);
    fireEvent.click(screen.getByRole("button", { name: "刷新 Top" }));
    await waitFor(() => expect(topReads()).toBe(2));
    expect(screen.getByText(/查询时间/)).toBeTruthy();
    view.scope("trial=other&from=300&to=400");
    await waitFor(() => expect(topReads()).toBe(3));
    const latest = fetch.mock.calls
      .filter(([url]) => url.pathname.endsWith("/request-top"))
      .at(-1)![0];
    expect(Object.fromEntries(latest.searchParams)).toEqual({
      trial: "other",
      from: "300",
      to: "400",
    });
    expect(view.container.querySelector("iframe")).toBeNull();
  });

  it("revokes a snapshot on 410 and does not retry merely by scrolling into view", async () => {
    let expired = false;
    const fetch = vi.fn(async (url: URL) =>
      url.pathname.endsWith("/request-top")
        ? expired
          ? new Response('{"reason":"detail_expired"}', { status: 410 })
          : response(topData)
        : response(monitorData),
    );
    setup(fetch);
    act(() => visibility(true));
    await screen.findByRole("list", { name: "所选范围 E2E 最慢请求" });
    expired = true;
    fireEvent.click(screen.getByRole("button", { name: "刷新 Top" }));
    await screen.findByRole("alert");
    expect(
      screen.queryByRole("list", { name: "所选范围 E2E 最慢请求" }),
    ).toBeNull();
    const before = fetch.mock.calls.length;
    act(() => visibility(false));
    act(() => visibility(true));
    await act(async () => {});
    expect(fetch.mock.calls).toHaveLength(before);
  });

  it("cancels an in-flight snapshot on unmount", async () => {
    let signal: AbortSignal | undefined;
    const fetch = vi.fn((url: URL, init: RequestInit) => {
      if (url.pathname.endsWith("/request-top")) {
        signal = init.signal ?? undefined;
        return new Promise<Response>((_, reject) =>
          signal?.addEventListener("abort", () =>
            reject(new DOMException("Aborted", "AbortError")),
          ),
        );
      }
      return Promise.resolve(response(monitorData));
    });
    const view = setup(fetch);
    act(() => visibility(true));
    await waitFor(() => expect(signal).toBeDefined());
    view.unmount();
    expect(signal?.aborted).toBe(true);
  });

  it("places the supplied activity beside a five-row brief and service, GPU and client in separate ordered panels", async () => {
    const five = {
      items: Array.from({ length: 5 }, (_, i) => ({
        ...topData.items[0],
        turn_id: `turn-${i}`,
        source_record: i + 1,
        request: `Trial 1 / Session ${i + 1} / Turn 1`,
      })),
    };
    const fetch = vi.fn(async (url: URL) =>
      response(url.pathname.endsWith("/request-top") ? five : monitorData),
    );
    const view = setup(fetch);
    act(() => visibility(true));
    const list = await screen.findByRole("list", {
      name: "所选范围 E2E 最慢请求",
    });
    expect(list.children).toHaveLength(5);
    expect(
      screen.getByTestId("activity-chart").closest(".desk-upper-row"),
    ).toBeTruthy();
    expect(
      view.container.querySelector(".desk-upper-row")?.children,
    ).toHaveLength(2);
    const panels = view.container.querySelector(".desk-monitor-grid")!.children;
    expect(
      [...panels].map((panel) => panel.getAttribute("aria-label")),
    ).toEqual(["推理服务监控", "GPU / NPU监控", "工具自身监控"]);
    expect(screen.getByText("Trial 1 / Session 1 / Turn 1")).toBeTruthy();
    expect(
      screen
        .getByRole("link", { name: /Trial 1 \/ Session 1 \/ Turn 1，E2E/ })
        .getAttribute("title"),
    ).toContain("Trial 1 / Session 1 / Turn 1");
  });

  it("keeps both hosts with GPU 0 visible when the metric matches and UUID is optional", async () => {
    const data = structuredClone(monitorData);
    data.items[2] = {
      group: "gpu",
      name: "GPU",
      state: "available",
      series: ["node-a:9400", "node-b:9400"].map((instance, i) => ({
        ...data.items[0].series[0],
        series_id: `gpu-${instance}-0`,
        metric: "DCGM_FI_DEV_GPU_UTIL",
        name: "GPU 利用率",
        unit: "%",
        value: i * 80,
        labels: { instance, gpu: "0" },
        identity: {
          instance,
          gpu: "0",
          ...(i === 0 ? { UUID: "GPU-optional" } : {}),
        },
        sample_time_basis: "prometheus_sample",
        max_age_ms: 15000,
        last_observation: {
          value: i * 80,
          sample_at_ms: 200,
          evaluated_at_ms: 200,
        },
        points: data.items[0].series[0].points.map((point) => ({
          ...point,
          value: i * 80,
        })),
      })),
    };
    setup(
      vi.fn(async (url: URL) =>
        response(url.pathname.endsWith("/request-top") ? topData : data),
      ),
    );
    act(() => visibility(true));
    const panel = await screen.findByRole("region", { name: "GPU / NPU监控" });
    await within(panel).findByText("node-a:9400 · GPU 0");
    expect(within(panel).getByText("node-b:9400 · GPU 0")).toBeTruthy();
    expect(within(panel).getByText("0.00 %")).toBeTruthy();
    expect(within(panel).getByText("80.00 %")).toBeTruthy();
    expect(within(panel).getAllByRole("img")).toHaveLength(2);
    expect(panel.textContent).not.toContain("部分系列");
  });

  it("marks shared GPU activity even when the selected window has no samples", async () => {
    const data = structuredClone(monitorData);
    data.items[2] = {
      group: "gpu",
      name: "GPU",
      scope: "shared_device",
      state: "no_samples",
      series: [],
    };
    setup(
      vi.fn(async (url: URL) =>
        response(url.pathname.endsWith("/request-top") ? topData : data),
      ),
    );
    act(() => visibility(true));
    const panel = await screen.findByRole("region", { name: "GPU / NPU监控" });
    await within(panel).findByText("所选时段无样本");
    expect(within(panel).getByText("共享设备活动")).toBeTruthy();
  });

  it("identifies a shared GPU target and explains why a pre-window sample is unavailable", async () => {
    const data = structuredClone(monitorData);
    const labels = {
      instance: "node-a:9400",
      gpu: "0",
      gpu_target_id: "dcgm-lab",
    };
    data.items[2] = {
      group: "gpu",
      name: "GPU",
      scope: "shared_device",
      state: "unknown",
      series: [
        {
          ...data.items[0].series[0],
          series_id: "gpu-shared",
          metric: "DCGM_FI_DEV_GPU_UTIL",
          name: "GPU 利用率",
          unit: "%",
          value: null,
          labels,
          identity: { ...labels, job: "gpu-shared" },
          state: "unknown",
          reason: "outside_window",
          sample_time_basis: "prometheus_sample",
          max_age_ms: 15000,
          last_observation: null,
          points: data.items[0].series[0].points.map((point) => ({
            ...point,
            value: null,
            sample_at_ms: 99,
            availability: "unavailable",
            reason: "outside_window",
            state: "unknown",
          })),
        },
      ],
    };
    setup(
      vi.fn(async (url: URL) =>
        response(url.pathname.endsWith("/request-top") ? topData : data),
      ),
    );
    act(() => visibility(true));
    const panel = await screen.findByRole("region", { name: "GPU / NPU监控" });
    await within(panel).findByText("样本时间不在所选时段");
    expect(within(panel).getByText("共享设备活动")).toBeTruthy();
    expect(
      within(panel).getByText(/目标 dcgm-lab · node-a:9400 · GPU 0/),
    ).toBeTruthy();
    expect(within(panel).queryByRole("img")).toBeNull();
  });

  it("identifies each engine before a long instance can hide its label", async () => {
    const data = structuredClone(monitorData);
    const group = data.items[0];
    group.group = "service";
    group.name = "推理服务";
    group.series = ["0", "1"].map((engine) => ({
      ...group.series[0],
      series_id: engine,
      metric: "vllm:num_requests_running",
      name: "vLLM 运行请求",
      labels: { instance: "router".repeat(30), engine },
      identity: { engine },
    }));
    setup(
      vi.fn(async (url: URL) =>
        response(url.pathname.endsWith("/request-top") ? topData : data),
      ),
    );
    act(() => visibility(true));
    for (const engine of ["0", "1"]) {
      const title = await screen.findByText(`vLLM 运行请求 · 引擎 ${engine}`);
      expect(title.closest(".desk-resource-name")).toBeTruthy();
    }
  });

  it("keeps the full time range, breaks missing and stale intervals, and retains isolated zero points", async () => {
    const data = structuredClone(monitorData);
    data.from_ms = 100;
    data.to_ms = 700;
    data.step_ms = 100;
    data.evaluation_count = 7;
    const series = data.items[0].series[0];
    series.state = "unknown";
    series.reason = "missing_sample";
    series.value = null;
    series.last_observation = {
      value: 0,
      sample_at_ms: 500,
      evaluated_at_ms: 500,
    };
    series.points = [null, 0, 1048576, null, 0, null, null].map((value, i) => ({
      evaluated_at_ms: (i + 1) * 100,
      sample_at_ms: value === null ? null : (i + 1) * 100,
      value,
      availability: value === null ? "unavailable" : "available",
      reason: value === null ? "missing_sample" : null,
      state: value === null ? "unknown" : "fresh",
    }));
    // A numerical value on a stale point must also break the line.
    series.points[3] = {
      evaluated_at_ms: 400,
      value: 1048576,
      sample_at_ms: 100,
      availability: "unavailable",
      reason: "stale",
      state: "stale",
    };
    data.items[0].series = [series];
    setup(
      vi.fn(async (url: URL) =>
        response(url.pathname.endsWith("/request-top") ? topData : data),
      ),
    );
    act(() => visibility(true));
    const plot = await screen.findByRole("img", {
      name: /RSS · host趋势，可用查询点 3\/7/,
    });
    expect(plot.querySelectorAll("polyline")).toHaveLength(1);
    expect(plot.querySelectorAll("circle")).toHaveLength(2);
    expect(plot.querySelector("polyline")?.getAttribute("points")).toBe(
      "22,30 41,30 41,4",
    );
    expect(plot.querySelectorAll("circle")[1].getAttribute("cx")).toBe("79");
    expect(screen.getByText(/上次观测 0.00 MiB/)).toBeTruthy();
    const row = plot.closest(".desk-resource-row")!;
    expect(row.querySelector("strong")?.textContent).toBe("—");
    expect(row.getAttribute("title")).toContain("不是原始采样覆盖率");
  });

  it("does not count repeated source timestamps as newly collected samples", async () => {
    const data = structuredClone(monitorData);
    data.items[0].series = [
      {
        ...data.items[0].series[0],
        points: data.items[0].series[0].points.map((point) => ({
          ...point,
          value: 1048576,
          sample_at_ms: 100,
        })),
      },
    ];
    setup(
      vi.fn(async (url: URL) =>
        response(url.pathname.endsWith("/request-top") ? topData : data),
      ),
    );
    act(() => visibility(true));
    const plot = await screen.findByRole("img", { name: /可用查询点 2\/2/ });
    expect(plot.getAttribute("aria-label")).not.toContain("样本");
    expect(plot.closest(".desk-resource-row")?.getAttribute("title")).toContain(
      "不是原始采样覆盖率",
    );
  });

  it("shows an explicit reason and no chart for unknown source time", async () => {
    const data = structuredClone(monitorData);
    const series = data.items[0].series[0];
    series.state = "unknown";
    series.value = null;
    series.reason = "unmatched_sample";
    series.last_observation = null;
    series.points = series.points.map((point) => ({
      ...point,
      value: null,
      sample_at_ms: null,
      availability: "unavailable",
      reason: "unmatched_sample",
      state: "unknown",
    }));
    data.items[0].series = [series];
    setup(
      vi.fn(async (url: URL) =>
        response(url.pathname.endsWith("/request-top") ? topData : data),
      ),
    );
    act(() => visibility(true));
    await screen.findByText("数值与来源时间无法匹配");
    const panel = screen.getByRole("region", { name: "工具自身监控" });
    expect(within(panel).queryByRole("img")).toBeNull();
    expect(panel.querySelector("strong")?.textContent).toBe("—");
    expect(panel.textContent).not.toContain("上次观测");
  });

  it("hides cached values and charts after a failed monitor refresh", async () => {
    let failed = false;
    const fetch = vi.fn(async (url: URL) => {
      if (url.pathname.endsWith("/request-top")) return response(topData);
      return failed
        ? new Response('{"reason":"backend_unreachable"}', { status: 503 })
        : response(monitorData);
    });
    const view = setup(fetch);
    act(() => visibility(true));
    await screen.findByText("1.00 MiB");
    failed = true;
    await act(() => view.client.refetchQueries({ type: "active" }));
    await screen.findByRole("alert");
    expect(screen.queryByText("1.00 MiB")).toBeNull();
    expect(screen.queryByRole("img")).toBeNull();
    expect(screen.getByText(/最后成功查询/)).toBeTruthy();
  });

  it("does not display the previous range while a different monitor scope is loading", async () => {
    const fetch = vi.fn(async (url: URL) => {
      if (url.pathname.endsWith("/request-top")) return response(topData);
      if (url.searchParams.get("trial") === "other")
        return new Promise<Response>(() => {});
      return response(monitorData);
    });
    const view = setup(fetch);
    act(() => visibility(true));
    await screen.findByText("1.00 MiB");
    view.scope("trial=other&from=300&to=400");
    await screen.findAllByText("正在读取资源样本…");
    expect(screen.queryByText("1.00 MiB")).toBeNull();
    expect(screen.queryByRole("img")).toBeNull();
  });
});
