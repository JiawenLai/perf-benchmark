import {
  afterEach,
  beforeAll,
  beforeEach,
  describe,
  expect,
  it,
  vi,
} from "vitest";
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
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import DiagnosticFrame from "../src/DiagnosticFrame";
import Run from "../src/pages/Run";
import RunDetail from "../src/pages/RunDetail";
import Requests from "../src/pages/Requests";

const originalScrollIntoView = Object.getOwnPropertyDescriptor(
  HTMLElement.prototype,
  "scrollIntoView",
);

vi.mock("../src/Plot", () => ({
  default: ({ title }: { title: string }) => (
    <div data-testid={title === "目标与实际负载" ? "load-trend" : "plot"} />
  ),
}));
vi.mock("../src/MetricExplorer", () => ({
  default: ({ controls }: { controls: import("react").ReactNode }) => (
    <div data-testid="result-dashboard">{controls}</div>
  ),
}));
vi.mock("../src/ResultDashboard", () => ({
  default: ({ presentation }: { presentation?: "support" }) => (
    <div
      data-testid={
        presentation === "support" ? "result-support" : "result-dashboard"
      }
    />
  ),
}));

beforeAll(async () => {
  // Keep the lazy result module's first load outside the navigation assertions.
  await import("../src/ResultDashboard");
});
beforeEach(() => {
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", {
    configurable: true,
    value: vi.fn(),
  });
  vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(private callback: IntersectionObserverCallback) {}
      observe(target: Element) {
        this.callback(
          [{ isIntersecting: true, target } as IntersectionObserverEntry],
          {} as IntersectionObserver,
        );
      }
      disconnect() {}
    },
  );
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  if (originalScrollIntoView)
    Object.defineProperty(
      HTMLElement.prototype,
      "scrollIntoView",
      originalScrollIntoView,
    );
  else Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView");
});

function LocationProbe() {
  const location = useLocation();
  return (
    <output aria-label="页面地址">{location.pathname + location.search}</output>
  );
}

const nativeMonitor = {
  scope: "run_resource",
  from_ms: 600000,
  to_ms: 900000,
  selected_from_ms: 0,
  selected_to_ms: 900000,
  step_ms: 300000,
  evaluation_count: 2,
  items: ["service", "gpu", "client"].map((group) => ({
    group,
    name: group,
    state: "available",
    series: (group === "gpu" ? ["exporter-a", "exporter-b"] : [group]).map(
      (source) => ({
        series_id: `${group}-${source}`,
        metric: `${group}_utilization`,
        name: `${group}核心指标`,
        unit: "%",
        identity: { instance: source, gpu: "0" },
        labels: { instance: source, gpu: "0" },
        value: 0,
        state: "fresh",
        reason: null,
        sample_time_basis: "collector_sample",
        max_age_ms: 4000,
        last_observation: {
          value: 0,
          sample_at_ms: 900000,
          evaluated_at_ms: 900000,
        },
        points: [600000, 900000].map((time) => ({
          evaluated_at_ms: time,
          value: 0,
          sample_at_ms: time,
          availability: "available",
          reason: null,
          state: "fresh",
        })),
      }),
    ),
  })),
};

function app(
  route: string,
  _requests = false,
  expired = false,
  runTimes = { start_ms: 100, end_ms: null as number | null },
  grafanaUrl: string | null = "https://host/grafana",
  monitor: object = nativeMonitor,
  tempoAvailable?: boolean,
  grafanaAvailable?: boolean,
) {
  const fetch = vi.fn(async (input: URL) => {
    const path = input.pathname;
    let data: object = { items: [] };
    if (path === "/api/runs/run")
      data = {
        items: [
          {
            name: "Run",
            status: "running",
            ...runTimes,
            run_url: "/d/perf-run?var-run=run&var-trial=%24__all&from=1&to=now",
            trend_status: expired
              ? "超出 7 天诊断保留期"
              : "运行中，见采集覆盖",
          },
        ],
      };
    if (path.endsWith("/trials"))
      data = {
        items: [
          {
            trial_id: "trial",
            name: "Trial",
            ordinal: 0,
            load_profile: {
              mode: "closed_loop",
              target_concurrency: 8,
              target_request_rate: null,
              target_session_rate: null,
              arrival_distribution: "constant",
            },
            resource_limits: {
              ready_capacity: 8,
              max_pending_sessions: 8,
              max_pending_requests: 8,
            },
            comparison: null,
            repetition: null,
            validity: null,
            execution_status: null,
          },
        ],
      };
    if (path.endsWith("/monitor")) {
      const group = input.searchParams.get("group");
      data =
        group && "items" in monitor && Array.isArray(monitor.items)
          ? {
              ...monitor,
              items: monitor.items.filter((item) => item.group === group),
            }
          : monitor;
    }
    if (path.endsWith("/windows")) data = { items: [{ window: "last30s" }] };
    if (path.endsWith("/metrics"))
      data = {
        items: [
          {
            name: "Trial",
            scope: "trial",
            scope_id: "trial",
            window: input.searchParams.get("window") || "overall",
            state: "partial",
            metric: "ttft",
            statistic: "p99",
            value: 1,
            unit: "ms",
            availability: "available",
          },
        ],
      };
    if (path.endsWith("/requests"))
      data = { items: [{ turn_id: "turn" }], total: 1 };
    if (path.endsWith("/turn"))
      data = {
        items: [
          {
            turn_id: "turn",
            trial_id: "trial",
            session_id: "session-1",
            trace_url:
              "/explore?schemaVersion=1&" +
              new URLSearchParams({
                panes: JSON.stringify({
                  workbench: {
                    datasource: "tempo",
                    queries: [{ query: "trace" }],
                    range: { from: "1", to: "2" },
                  },
                }),
              }),
          },
        ],
      };
    if (path.endsWith("/attempts"))
      data = {
        items: [
          {
            attempt: 2,
            trial_id: "trial",
            trace_url:
              "/explore?schemaVersion=1&" +
              new URLSearchParams({
                panes: JSON.stringify({
                  workbench: {
                    datasource: "tempo",
                    queries: [{ query: "attempt-trace" }],
                    range: { from: "3", to: "4" },
                  },
                }),
              }),
          },
        ],
        total: 1,
      };
    return new Response(JSON.stringify(data));
  });
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  const settings = {
    control_enabled: false,
    grafana_url: grafanaUrl,
    grafana_available: grafanaAvailable,
    tempo_available: tempoAvailable,
  };
  const view = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[route]}>
        <Routes>
          <Route
            path="/runs/:runId"
            element={<Run key="desk" settings={settings} />}
          />
          <Route
            path="/runs/:runId/results"
            element={<Run key="results" fullResults settings={settings} />}
          />
          <Route
            path="/runs/:runId/trace"
            element={<RunDetail key="trace" kind="trace" settings={settings} />}
          />
          <Route
            path="/runs/:runId/diagnostics"
            element={
              <RunDetail
                key="diagnostics"
                kind="diagnostics"
                settings={settings}
              />
            }
          />
          <Route
            path="/runs/:runId/requests"
            element={<Requests settings={settings} />}
          />
        </Routes>
        <LocationProbe />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...view, fetch, client };
}

async function openTrace() {
  const disclosure = await screen.findByText("请求与资源诊断", { exact: true });
  if (!disclosure.parentElement?.hasAttribute("open"))
    fireEvent.click(disclosure);
  fireEvent.click(await screen.findByRole("link", { name: "完整 Trace ↗" }));
  await screen.findByRole("heading", { name: "请求与 Trace" });
}

async function openMonitor(container: HTMLElement) {
  const disclosure = screen.queryByText("请求与资源诊断", { exact: true });
  if (disclosure && !disclosure.parentElement?.hasAttribute("open")) {
    fireEvent.click(disclosure);
    await screen.findByRole("region", { name: "推理服务监控" });
  }
  const summary = screen.queryByRole("region", { name: "推理服务监控" });
  if (summary)
    fireEvent.click(within(summary).getByRole("link", { name: "展开 ↗" }));
  else fireEvent.click(screen.getByRole("button", { name: "监控与排查" }));
  await screen.findByRole("region", { name: "推理服务监控" });
  fireEvent.click(
    screen.getByText("高级诊断：完整 Grafana 看板", { exact: true }),
  );
  await waitFor(() => expect(container.querySelector("iframe")).not.toBeNull());
}

function openRange() {
  fireEvent.click(screen.getByText("轮次与精确时段", { exact: true }));
}

describe("desk diagnostics and detail routes", () => {
  it("requests the selected NPU and shows all three native gauges", async () => {
    const labels = { instance: "ascend-node:8082", id: "1", vdie_id: "uuid-1" };
    const gauges = [
      ["npu_chip_info_utilization", "AI Core 利用率", "%"],
      ["npu_chip_info_hbm_used_memory", "HBM 已用容量", "MB"],
      ["npu_chip_info_power", "NPU 功耗", "W"],
    ];
    const monitor = {
      ...nativeMonitor,
      items: [
        {
          group: "gpu",
          state: "available",
          devices: [{ key: "card-1", label: "ascend-node:8082 · NPU 1" }],
          series: gauges.map(([metric, name, unit]) => ({
            ...nativeMonitor.items[0].series[0],
            metric,
            name,
            unit,
            series_id: metric,
            labels,
            identity: labels,
          })),
        },
      ],
    };
    const view = app(
      "/runs/run/diagnostics?section=gpu",
      false,
      false,
      undefined,
      null,
      monitor,
    );
    fireEvent.change(await screen.findByRole("combobox", { name: "设备" }), {
      target: { value: "card-1" },
    });
    expect(await screen.findByText("0 W")).toBeTruthy();
    expect(screen.getByText("0 MB")).toBeTruthy();
    expect(screen.getByText("0 %")).toBeTruthy();
    expect(
      screen.getByRole("img", {
        name: /AI Core 利用率 · ascend-node:8082 · NPU 1/,
      }),
    ).toBeTruthy();
    expect(
      view.fetch.mock.calls.some(
        ([url]) => url.searchParams.get("device") === "card-1",
      ),
    ).toBe(true);
  });
  it("requests only the selected resource group and preserves sources and the actual range", async () => {
    const view = app(
      "/runs/run/diagnostics?trial=trial&from=0&to=900000",
      false,
      false,
      { start_ms: 0, end_ms: 900000 },
      null,
    );
    expect(
      await screen.findByRole("img", { name: /service核心指标/ }),
    ).toBeTruthy();
    expect(screen.queryByRole("img", { name: /gpu核心指标/ })).toBeNull();
    expect(
      screen.queryByRole("region", { name: "请求与资源诊断摘要" }),
    ).toBeNull();
    expect(view.container.querySelector("iframe")).toBeNull();
    const range = screen.getByLabelText("资源实际查询范围");
    expect(range.textContent).toContain("600000 → 900000");
    expect(range.textContent).toContain("末 5 分钟");
    expect(range.textContent).toContain("run_resource");
    expect(range.textContent).toContain("不代表所选轮次独占");
    fireEvent.click(
      within(screen.getByRole("navigation", { name: "诊断分类" })).getByRole(
        "link",
        { name: "GPU / NPU" },
      ),
    );
    expect(
      await screen.findByRole("img", { name: /gpu核心指标 · exporter-a/ }),
    ).toBeTruthy();
    expect(
      screen.getByRole("img", { name: /gpu核心指标 · exporter-b/ }),
    ).toBeTruthy();
    expect(screen.queryByRole("img", { name: /service核心指标/ })).toBeNull();
    expect(
      within(
        screen.getByRole("region", { name: "GPU / NPU监控" }),
      ).getAllByText("0 %"),
    ).toHaveLength(2);
    expect(
      view.fetch.mock.calls.some(([url]) =>
        url.pathname.endsWith("/request-top"),
      ),
    ).toBe(false);
    fireEvent.click(
      within(screen.getByRole("navigation", { name: "诊断分类" })).getByRole(
        "link",
        { name: "工具自身" },
      ),
    );
    expect(
      await screen.findByRole("img", { name: /client核心指标/ }),
    ).toBeTruthy();
    expect(screen.queryByRole("img", { name: /gpu核心指标/ })).toBeNull();
    expect(
      view.fetch.mock.calls
        .filter(([url]) => url.pathname.endsWith("/monitor"))
        .map(([url]) => Object.fromEntries(url.searchParams)),
    ).toEqual([
      { trial: "trial", from: "0", to: "900000", group: "service" },
      { trial: "trial", from: "0", to: "900000", group: "gpu" },
      { trial: "trial", from: "0", to: "900000", group: "client" },
    ]);
    view.unmount();
    view.client.clear();
  });

  it("opens monitoring after the registered task produces its first result", async () => {
    const times = { start_ms: 100, end_ms: null, results_ready: false };
    const view = app("/runs/run/diagnostics?section=gpu", false, false, times);
    try {
      await screen.findByText("等待任务写入正式结果…");
      const paths = () => view.fetch.mock.calls.map(([url]) => url.pathname);
      expect(paths()).not.toContain("/api/runs/run/trials");
      expect(paths()).not.toContain("/api/runs/run/monitor");
      times.results_ready = true;
      fireEvent(document, new Event("visibilitychange"));
      await waitFor(() => expect(paths()).toContain("/api/runs/run/monitor"));
      expect(paths()).toContain("/api/runs/run/trials");
      expect(screen.queryByText("等待任务写入正式结果…")).toBeNull();
    } finally {
      view.unmount();
      view.client.clear();
    }
  });

  it("refreshes visible native monitoring through Run completion and recovers on manual refresh", async () => {
    vi.useFakeTimers();
    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
    const view = app("/runs/run/diagnostics?section=gpu&to=now");
    const original = view.fetch.getMockImplementation()!;
    let finished = false;
    let monitorError = false;
    view.fetch.mockImplementation(async (url) => {
      if (finished && url.pathname === "/api/runs/run") {
        return Response.json({ items: [{ name: "Run", status: "succeeded" }] });
      }
      if (monitorError && url.pathname.endsWith("/monitor")) {
        return Response.json({ reason: "monitor failed" }, { status: 502 });
      }
      return original(url);
    });
    const monitorReads = () =>
      view.fetch.mock.calls
        .map(([url]) => url)
        .filter((url) => url.pathname.endsWith("/monitor"));
    try {
      await act(() => vi.advanceTimersByTimeAsync(10));
      expect(monitorReads()).toHaveLength(1);
      hidden.mockReturnValue(true);
      fireEvent(document, new Event("visibilitychange"));
      await act(() => vi.advanceTimersByTimeAsync(5000));
      expect(monitorReads()).toHaveLength(1);
      hidden.mockReturnValue(false);
      fireEvent(document, new Event("visibilitychange"));
      await act(() => vi.advanceTimersByTimeAsync(10));
      expect(monitorReads()).toHaveLength(2);

      finished = true;
      await act(() => vi.advanceTimersByTimeAsync(5010));
      expect(monitorReads()).toHaveLength(4);
      await act(() => vi.advanceTimersByTimeAsync(10_000));
      expect(monitorReads()).toHaveLength(4);

      monitorError = true;
      const refresh = screen.getByRole("button", { name: "刷新" });
      fireEvent.click(refresh);
      await act(() => vi.advanceTimersByTimeAsync(10));
      expect(monitorReads()).toHaveLength(5);
      expect(screen.getByText("monitor failed")).toBeTruthy();
      monitorError = false;
      fireEvent.click(refresh);
      await act(() => vi.advanceTimersByTimeAsync(10));
      expect(monitorReads()).toHaveLength(6);
      expect(screen.queryByText("monitor failed")).toBeNull();
      expect(
        monitorReads().every((url) => url.searchParams.get("group") === "gpu"),
      ).toBe(true);
    } finally {
      view.unmount();
      view.client.clear();
    }
  });

  it("reloads the final monitor window when returning to a group last seen mid-Run", async () => {
    vi.useFakeTimers();
    const view = app("/runs/run/diagnostics?section=gpu");
    const original = view.fetch.getMockImplementation()!;
    let finished = false;
    let finishGpu!: () => void;
    const pendingGpu = new Promise<void>((resolve) => {
      finishGpu = resolve;
    });
    view.fetch.mockImplementation(async (url) => {
      if (finished && url.pathname === "/api/runs/run")
        return Response.json({ items: [{ name: "Run", status: "succeeded" }] });
      if (
        finished &&
        url.pathname.endsWith("/monitor") &&
        url.searchParams.get("group") === "gpu"
      ) {
        await pendingGpu;
        return Response.json({
          ...nativeMonitor,
          to_ms: 901000,
          items: [{ group: "gpu", state: "no_samples", series: [] }],
        });
      }
      return original(url);
    });
    const gpuReads = () =>
      view.fetch.mock.calls.filter(
        ([url]) =>
          url.pathname.endsWith("/monitor") &&
          url.searchParams.get("group") === "gpu",
      ).length;
    try {
      await act(() => vi.advanceTimersByTimeAsync(10));
      expect(
        screen.getByRole("img", { name: /gpu核心指标 · exporter-a/ }),
      ).toBeTruthy();
      const nav = screen.getByRole("navigation", { name: "诊断分类" });
      fireEvent.click(within(nav).getByRole("link", { name: "推理服务" }));
      await act(() => vi.advanceTimersByTimeAsync(10));
      finished = true;
      await act(() => vi.advanceTimersByTimeAsync(5010));
      expect(screen.getByText("已完成", { exact: true })).toBeTruthy();
      expect(gpuReads()).toBe(1);
      fireEvent.click(within(nav).getByRole("link", { name: "GPU / NPU" }));
      await act(() => vi.advanceTimersByTimeAsync(10));
      expect(gpuReads()).toBe(2);
      expect(screen.queryByRole("img", { name: /gpu核心指标/ })).toBeNull();
      expect(screen.queryByLabelText("资源实际查询范围")).toBeNull();
      expect(screen.getByText("正在读取资源样本…")).toBeTruthy();
      finishGpu();
      await act(() => vi.advanceTimersByTimeAsync(10));
      expect(screen.getByText("所选时段无样本")).toBeTruthy();
      expect(screen.getByLabelText("资源实际查询范围").textContent).toContain(
        "901000",
      );
      expect(gpuReads()).toBe(2);
    } finally {
      finishGpu();
      view.unmount();
      view.client.clear();
    }
  });

  it("reports the clipped shared GPU query window rather than the overview viewport", async () => {
    const monitor = {
      ...nativeMonitor,
      items: nativeMonitor.items.map((item) =>
        item.group === "gpu"
          ? {
              ...item,
              scope: "shared_device",
              query_window: {
                from_ms: 700000,
                to_ms: 700000,
                evaluation_count: 1,
              },
              series: item.series.map((row) => ({
                ...row,
                points: [
                  {
                    ...row.points[0],
                    evaluated_at_ms: 700000,
                    sample_at_ms: 700000,
                  },
                ],
              })),
            }
          : item,
      ),
    };
    const view = app(
      "/runs/run/diagnostics?section=gpu&from=0&to=900000",
      false,
      false,
      { start_ms: 700000, end_ms: 700000 },
      null,
      monitor,
    );
    try {
      const range = await screen.findByLabelText("资源实际查询范围");
      expect(range.textContent).toContain("700000 → 700000");
      expect(range.textContent).toContain("1 个查询点");
      expect(range.textContent).toContain("共享设备活动");
      const chart = screen.getByRole("img", {
        name: /gpu核心指标 · exporter-a/,
      });
      expect(chart.querySelector("circle")?.getAttribute("cx")).toBe("60");
    } finally {
      view.unmount();
      view.client.clear();
    }
  });

  it("clears native charts immediately while a new resource scope is loading", async () => {
    const view = app("/runs/run/diagnostics?trial=trial&from=100&to=200");
    await screen.findByRole("img", { name: /service核心指标/ });
    const original = view.fetch.getMockImplementation()!;
    view.fetch.mockImplementation((url) =>
      url.pathname.endsWith("/monitor") &&
      url.searchParams.get("from") === "150"
        ? new Promise<Response>(() => {})
        : original(url),
    );
    openRange();
    fireEvent.change(screen.getByRole("textbox", { name: "开始时间" }), {
      target: { value: "150" },
    });
    fireEvent.click(screen.getByRole("button", { name: "应用时段" }));
    await screen.findByText("正在读取资源样本…");
    expect(screen.queryByRole("img")).toBeNull();
    expect(screen.queryByLabelText("资源实际查询范围")).toBeNull();
    view.unmount();
    view.client.clear();
  });

  it("unloads advanced Grafana when returning from a dedicated diagnostic panel", async () => {
    const view = app("/runs/run/diagnostics?trial=trial&from=100&to=200");
    await screen.findByRole("img", { name: /service核心指标/ });
    fireEvent.click(
      screen.getByText("高级诊断：完整 Grafana 看板", { exact: true }),
    );
    await waitFor(() =>
      expect(view.container.querySelector("iframe")).not.toBeNull(),
    );
    const nav = screen.getByRole("navigation", { name: "诊断分类" });
    fireEvent.click(within(nav).getByRole("link", { name: "日志" }));
    await waitFor(() =>
      expect(
        new URL(view.container.querySelector("iframe")!.src).searchParams.get(
          "viewPanel",
        ),
      ).toBe("95"),
    );
    fireEvent.click(within(nav).getByRole("link", { name: "推理服务" }));
    await screen.findByRole("img", { name: /service核心指标/ });
    expect(view.container.querySelector("iframe")).toBeNull();
    view.unmount();
    view.client.clear();
  });

  it("keeps all core metric sources visible and expands remaining metrics and coverage without inventing time truncation", async () => {
    const base = nativeMonitor.items[0].series[0];
    const monitor = {
      ...nativeMonitor,
      selected_from_ms: 600000,
      items: [
        {
          group: "service",
          state: "available",
          truncated: true,
          series: [
            {
              ...base,
              series_id: "a-1",
              metric: "a",
              name: "核心 A",
              labels: { instance: "host-a", gpu: "0" },
              identity: { instance: "host-a", gpu: "0" },
            },
            {
              ...base,
              series_id: "a-2",
              metric: "a",
              name: "核心 A",
              labels: { instance: "host-b", gpu: "0" },
              identity: { instance: "host-b", gpu: "0" },
            },
            { ...base, series_id: "b", metric: "b", name: "核心 B" },
            { ...base, series_id: "c", metric: "c", name: "补充 C" },
          ],
        },
      ],
    };
    const view = app(
      "/runs/run/diagnostics",
      false,
      false,
      undefined,
      null,
      monitor,
    );
    expect(
      await screen.findByRole("img", { name: /核心 A · host-a/ }),
    ).toBeTruthy();
    expect(screen.getByRole("img", { name: /核心 A · host-b/ })).toBeTruthy();
    expect(screen.getByRole("img", { name: /核心 B/ })).toBeTruthy();
    expect(screen.queryByRole("img", { name: /补充 C/ })).toBeNull();
    expect(screen.getByLabelText("资源实际查询范围").textContent).not.toContain(
      "所选范围较长",
    );
    expect(screen.getByText(/截至所选结束时刻 · 部分系列/)).toBeTruthy();
    fireEvent.click(screen.getByText(/更多指标与覆盖详情/));
    expect(await screen.findByRole("img", { name: /补充 C/ })).toBeTruthy();
    expect(
      screen.getAllByText(/不是原始采样覆盖率；时效门槛 4 秒/),
    ).toHaveLength(4);
    view.unmount();
    view.client.clear();
  });

  it.each([
    ["logs", "95"],
    ["profiling", "96"],
  ])("keeps %s on its dedicated iframe path", async (section, panel) => {
    const view = app(
      `/runs/run/diagnostics?section=${section}&trial=trial&from=100&to=200`,
    );
    await waitFor(() =>
      expect(view.container.querySelector("iframe")).not.toBeNull(),
    );
    const url = new URL(view.container.querySelector("iframe")!.src);
    expect(url.searchParams.get("viewPanel")).toBe(panel);
    expect(url.searchParams.get("var-trial")).toBe("trial");
    expect(url.searchParams.get("from")).toBe("100");
    expect(url.searchParams.get("to")).toBe("200");
    expect(
      view.fetch.mock.calls.some(([url]) =>
        /\/(monitor|request-top)$/.test(url.pathname),
      ),
    ).toBe(false);
    view.unmount();
    view.client.clear();
  });

  it("groups the five exact task destinations and marks only the active route", async () => {
    const view = app("/runs/run/requests?trial=trial&from=100&to=200");
    const nav = screen.getByRole("navigation", { name: "任务页面" });
    for (const name of ["概览", "请求", "诊断"])
      expect(within(nav).getByRole("group", { name })).toBeTruthy();
    expect(nav.querySelectorAll('[aria-current="page"]')).toHaveLength(1);
    for (const label of [
      "压测现场",
      "测试结果",
      "请求明细",
      "请求 Trace",
      "资源诊断",
    ]) {
      const href = within(nav)
        .getByRole("link", { name: label })
        .getAttribute("href")!;
      const params = new URL(href, "http://workbench").searchParams;
      expect(params.get("trial")).toBe("trial");
      expect(params.get("from")).toBe("100");
      expect(params.get("to")).toBe("200");
    }
    view.unmount();
    view.client.clear();
  });
  it("opens grouped full results without timeline reads and preserves the statistics query across diagnostics", async () => {
    const view = app("/runs/run/results?trial=trial&window=last30s&view=means");
    await screen.findByTestId("result-dashboard");
    expect(
      screen
        .getByRole("link", { name: "测试结果" })
        .getAttribute("aria-current"),
    ).toBe("page");
    expect(
      view.fetch.mock.calls.some(([url]) => /\/requests$/.test(url.pathname)),
    ).toBe(false);
    expect(
      view.fetch.mock.calls.filter(([url]) => url.pathname.endsWith("/series")),
    ).toHaveLength(0);
    expect(screen.getByLabelText("页面地址").textContent).toContain(
      "trial=trial",
    );
    expect(screen.queryByRole("combobox", { name: "统计范围" })).toBeNull();
    expect(screen.queryByTestId("load-trend")).toBeNull();
    expect(
      view.fetch.mock.calls
        .filter(([url]) => url.pathname.endsWith("/metrics"))
        .every(
          ([url]) =>
            !url.searchParams.has("trial") &&
            url.searchParams.get("window") === "last30s",
        ),
    ).toBe(true);
    expect(
      screen.queryByRole("region", { name: "请求与资源诊断摘要" }),
    ).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "指标统计" }));
    await screen.findByRole("table", { name: "请求延迟 · 分布" });
    expect(
      (screen.getByRole("combobox", { name: "统计范围" }) as HTMLSelectElement)
        .value,
    ).toBe("last30s");
    await waitFor(() =>
      expect(
        view.fetch.mock.calls.some(
          ([url]) =>
            url.pathname.endsWith("/metrics") &&
            url.searchParams.get("trial") === "trial",
        ),
      ).toBe(true),
    );
    fireEvent.click(screen.getByRole("tab", { name: "测试信息" }));
    fireEvent.click(
      screen.getByText("查看完整统计数据（高级）", { exact: true }),
    );
    expect(
      (
        (await screen.findByRole("combobox", {
          name: "统计内容",
        })) as HTMLSelectElement
      ).value,
    ).toBe("means");
    fireEvent.click(screen.getByRole("link", { name: "压测现场" }));
    await openMonitor(view.container);
    expect(
      new URL(view.container.querySelector("iframe")!.src).searchParams.get(
        "var-trial",
      ),
    ).toBe("trial");
    fireEvent.click(screen.getByRole("link", { name: "← 返回工作台" }));
    expect(view.container.querySelector("iframe")).toBeNull();
    fireEvent.click(screen.getByRole("link", { name: "全部图表与统计 ↗" }));
    fireEvent.click(screen.getByRole("tab", { name: "测试信息" }));
    fireEvent.click(
      screen.getByText("查看完整统计数据（高级）", { exact: true }),
    );
    expect(
      (
        (await screen.findByRole("combobox", {
          name: "统计内容",
        })) as HTMLSelectElement
      ).value,
    ).toBe("means");
    view.unmount();
    view.client.clear();
  });

  it("uses readable choices while sending the original metric and window keys", async () => {
    const view = app("/runs/run");
    fireEvent.click(screen.getByRole("link", { name: "测试结果" }));
    await screen.findByTestId("result-dashboard");
    expect(screen.queryByRole("combobox", { name: "统计范围" })).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "指标统计" }));
    const option = await screen.findByRole("option", { name: "最后 30 秒" });
    expect(option.getAttribute("value")).toBe("last30s");
    expect(screen.queryByTestId("plot")).toBeNull();
    expect(screen.queryByTestId("load-trend")).toBeNull();
    const before = view.fetch.mock.calls.length;
    fireEvent.change(screen.getByRole("combobox", { name: "统计范围" }), {
      target: { value: "last30s" },
    });
    await waitFor(() =>
      expect(
        view.fetch.mock.calls.some(
          ([url]) =>
            url.pathname.endsWith("/metrics") &&
            url.searchParams.get("window") === "last30s",
        ),
      ).toBe(true),
    );
    expect(
      view.fetch.mock.calls
        .slice(before)
        .some(([url]) => url.pathname.endsWith("/series")),
    ).toBe(false);
    fireEvent.click(screen.getByRole("link", { name: "压测现场" }));
    await screen.findByRole("region", { name: "测试过程监控" });
    expect(
      within(screen.getByRole("combobox", { name: "监控分布曲线" }))
        .getByRole("option", { name: "P99" })
        .getAttribute("value"),
    ).toBe("p99");
    fireEvent.change(screen.getByRole("combobox", { name: "监控分布曲线" }), {
      target: { value: "p99" },
    });
    await waitFor(() =>
      expect(
        view.fetch.mock.calls.some(
          ([url]) =>
            url.pathname.endsWith("/series") &&
            url.searchParams.get("metric") === "ttft" &&
            url.searchParams.get("statistics") === "p99",
        ),
      ).toBe(true),
    );
    view.unmount();
    view.client.clear();
  });
  it("loads only the selected view, keeps scope, pauses result polling and releases the frame", async () => {
    const view = app("/runs/run?trial=trial&from=100&to=200");
    fireEvent.click(screen.getByRole("link", { name: "测试结果" }));
    await screen.findByTestId("result-dashboard");
    expect(screen.queryByTestId("plot")).toBeNull();
    expect(screen.queryByTestId("load-trend")).toBeNull();
    fireEvent.click(screen.getByRole("link", { name: "压测现场" }));
    await waitFor(() => expect(screen.getAllByTestId("plot")).toHaveLength(6));
    expect(view.container.querySelector("iframe")).toBeNull();
    await openMonitor(view.container);
    await waitFor(() => expect(screen.queryByTestId("plot")).toBeNull());
    const frame = view.container.querySelector("iframe")!;
    const url = new URL(frame.src);
    expect(url.pathname).toBe("/grafana/d/perf-run");
    expect(Object.fromEntries(url.searchParams)).toMatchObject({
      "var-run": "run",
      "var-trial": "trial",
      from: "100",
      to: "200",
      kiosk: "1",
      theme: "light",
    });
    expect(url.searchParams.get("timezone")).toBe(
      Intl.DateTimeFormat().resolvedOptions().timeZone,
    );
    const heavyReads = () =>
      view.fetch.mock.calls.filter(([url]) =>
        /\/(series|metrics|windows|statistics)$/.test(url.pathname),
      ).length;
    const before = heavyReads();
    vi.useFakeTimers();
    await act(() => vi.advanceTimersByTimeAsync(6000));
    expect(heavyReads()).toBe(before);
    fireEvent.click(screen.getByRole("link", { name: "← 返回工作台" }));
    expect(view.container.querySelector("iframe")).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(6000));
    expect(heavyReads()).toBeGreaterThan(before);
    vi.useRealTimers();
    view.unmount();
    view.client.clear();
  });

  it("keeps expired diagnostic details unmounted while the permanent result remains readable", async () => {
    const view = app("/runs/run", false, true);
    fireEvent.click(screen.getByRole("link", { name: "测试结果" }));
    await screen.findByTestId("result-dashboard");
    fireEvent.click(screen.getByRole("link", { name: "资源诊断" }));
    expect(
      await screen.findByText("已超出七天诊断保留期，正式汇总仍可查看。"),
    ).toBeTruthy();
    expect(view.container.querySelector("iframe")).toBeNull();
    fireEvent.click(screen.getByRole("link", { name: "← 返回工作台" }));
    fireEvent.click(screen.getByRole("link", { name: "测试结果" }));
    expect(await screen.findByTestId("result-dashboard")).toBeTruthy();
    expect(screen.queryByTestId("load-trend")).toBeNull();
    view.unmount();
    view.client.clear();
  });

  it("starts in the scene, pauses automatic reads and resumes without losing the selected scope", async () => {
    const view = app("/runs/run?trial=trial&from=100&to=200");
    expect(
      screen
        .getByRole("link", { name: "压测现场" })
        .getAttribute("aria-current"),
    ).toBe("page");
    fireEvent.click(await screen.findByText("请求与资源诊断", { exact: true }));
    await waitFor(() =>
      expect(
        view.fetch.mock.calls.some(([url]) =>
          url.pathname.endsWith("/request-top"),
        ),
      ).toBe(true),
    );
    await waitFor(() => expect(screen.getAllByTestId("plot")).toHaveLength(6));
    expect(
      new Set(
        view.fetch.mock.calls
          .filter(([url]) => url.pathname.endsWith("/series"))
          .map(([url]) => url.searchParams.get("metric")),
      ),
    ).toEqual(
      new Set([
        "ttft",
        "tpot",
        "e2e",
        "itl",
        "input_tokens",
        "output_tokens",
        "workload_completion",
        "actual_in_flight_concurrency",
        "offered_rps",
        "pre_output_concurrency",
        "output_concurrency",
        "completed_rps",
      ]),
    );
    fireEvent.click(screen.getByRole("button", { name: "暂停更新" }));
    const before = view.fetch.mock.calls.length;
    vi.useFakeTimers();
    await act(() => vi.advanceTimersByTimeAsync(6000));
    expect(view.fetch.mock.calls.length).toBe(before);
    fireEvent.click(screen.getByRole("button", { name: "继续更新" }));
    await act(() => vi.advanceTimersByTimeAsync(6000));
    expect(view.fetch.mock.calls.length).toBeGreaterThan(before);
    expect(
      view.fetch.mock.calls
        .filter(([url]) => url.pathname.endsWith("/request-top"))
        .every(
          ([url]) =>
            url.searchParams.get("trial") === "trial" &&
            url.searchParams.get("from") === "100" &&
            url.searchParams.get("to") === "200",
        ),
    ).toBe(true);
    vi.useRealTimers();
    view.unmount();
    view.client.clear();
  });

  it.each(["edit", "reset"])(
    "clears the selected request when the diagnostic time range changes (%s)",
    async (action) => {
      const view = app(
        "/runs/run/trace?trial=trial&from=100&to=200&selected_turn=turn&timeline_page=2",
      );
      await waitFor(() =>
        expect(
          view.fetch.mock.calls.some(([url]) =>
            url.pathname.endsWith("/timeline"),
          ),
        ).toBe(true),
      );
      await openMonitor(view.container);
      openRange();
      const before = view.fetch.mock.calls.length;
      if (action === "edit") {
        fireEvent.change(screen.getByRole("textbox", { name: "开始时间" }), {
          target: { value: "150" },
        });
        fireEvent.click(screen.getByRole("button", { name: "应用时段" }));
      } else
        fireEvent.click(
          screen.getByRole("button", { name: "查看整个测试过程" }),
        );
      expect(screen.getByLabelText("页面地址").textContent).not.toContain(
        "selected_turn",
      );
      expect(screen.getByLabelText("页面地址").textContent).not.toContain(
        "timeline_page",
      );
      fireEvent.click(screen.getByRole("link", { name: "← 返回工作台" }));
      await openTrace();
      await waitFor(() =>
        expect(
          view.fetch.mock.calls
            .slice(before)
            .some(([url]) => url.pathname.endsWith("/requests")),
        ).toBe(true),
      );
      expect(
        view.fetch.mock.calls
          .slice(before)
          .some(([url]) => url.pathname.endsWith("/timeline")),
      ).toBe(false);
      const request = view.fetch.mock.calls
        .slice(before)
        .find(([url]) => url.pathname.endsWith("/requests"))![0];
      expect(request.searchParams.get("from")).toBe(
        action === "edit" ? "150" : null,
      );
      expect(request.searchParams.get("to")).toBe(
        action === "edit" ? "200" : null,
      );
      view.unmount();
      view.client.clear();
    },
  );

  it("keeps time edits as drafts and applies both bounds together before clearing old request evidence", async () => {
    const view = app(
      "/runs/run/trace?trial=trial&from=100&to=200&selected_turn=turn",
    );
    await waitFor(() =>
      expect(
        view.fetch.mock.calls.some(([url]) =>
          url.pathname.endsWith("/timeline"),
        ),
      ).toBe(true),
    );
    await openMonitor(view.container);
    openRange();
    const before = view.fetch.mock.calls.length;
    const start = screen.getByRole("textbox", { name: "开始时间" });
    for (const value of ["1", "15", "150"])
      fireEvent.change(start, { target: { value } });
    fireEvent.change(screen.getByRole("textbox", { name: "结束时间" }), {
      target: { value: "180" },
    });
    expect(view.fetch.mock.calls.length).toBe(before);
    let url = new URL(view.container.querySelector("iframe")!.src);
    expect(url.searchParams.get("from")).toBe("100");
    expect(url.searchParams.get("to")).toBe("200");
    fireEvent.click(screen.getByRole("button", { name: "应用时段" }));
    url = new URL(view.container.querySelector("iframe")!.src);
    expect(url.searchParams.get("from")).toBe("150");
    expect(url.searchParams.get("to")).toBe("180");
    fireEvent.click(screen.getByRole("link", { name: "← 返回工作台" }));
    await openTrace();
    await waitFor(() =>
      expect(
        view.fetch.mock.calls
          .slice(before)
          .some(
            ([url]) =>
              url.pathname.endsWith("/requests") &&
              url.searchParams.get("from") === "150" &&
              url.searchParams.get("to") === "180",
          ),
      ).toBe(true),
    );
    expect(
      view.fetch.mock.calls
        .slice(before)
        .some(([url]) => url.pathname.endsWith("/timeline")),
    ).toBe(false);
    view.unmount();
    view.client.clear();
  });

  it.each([
    ["invalid format", "abc", "200", null, "毫秒时间戳"],
    ["negative start", "-1", "200", null, "0 到"],
    ["negative end", "100", "-1", null, "0 到"],
    ["start above the limit", "1000000000000001", "200", null, "0 到"],
    ["end above the limit", "100", "1000000000000001", null, "0 到"],
    ["reversed bounds", "201", "200", null, "不能晚于"],
    ["default start after end", "", "99", null, "不能晚于"],
    ["start after default end", "201", "", 200, "不能晚于"],
    ["start after now", String(Date.now() + 60_000), "now", null, "不能晚于"],
  ])(
    "rejects %s locally while preserving the applied range and selected request",
    async (_name, from, to, end_ms, message) => {
      const view = app(
        "/runs/run/trace?trial=trial&from=100&to=200&selected_turn=turn",
        false,
        false,
        { start_ms: 100, end_ms: end_ms as number | null },
      );
      await waitFor(() =>
        expect(
          view.fetch.mock.calls.some(([url]) =>
            url.pathname.endsWith("/timeline"),
          ),
        ).toBe(true),
      );
      await openMonitor(view.container);
      openRange();
      const before = view.fetch.mock.calls.length;
      fireEvent.change(screen.getByRole("textbox", { name: "开始时间" }), {
        target: { value: from },
      });
      fireEvent.change(screen.getByRole("textbox", { name: "结束时间" }), {
        target: { value: to },
      });
      fireEvent.click(screen.getByRole("button", { name: "应用时段" }));
      expect(screen.getByRole("alert").textContent).toContain(message);
      expect(view.fetch.mock.calls.length).toBe(before);
      const url = new URL(view.container.querySelector("iframe")!.src);
      expect(url.searchParams.get("from")).toBe("100");
      expect(url.searchParams.get("to")).toBe("200");
      fireEvent.click(screen.getByRole("link", { name: "← 返回工作台" }));
      await openTrace();
      const href = screen
        .getByRole("link", { name: "完整请求列表" })
        .getAttribute("href")!;
      expect(new URLSearchParams(href.split("?")[1]).get("selected_turn")).toBe(
        "turn",
      );
      expect(
        screen.getByRole("group", { name: "当前选择的请求" }).textContent,
      ).toContain("turn");
      view.unmount();
      view.client.clear();
    },
  );

  it.each([
    ["inclusive limits", "0", "1000000000000000"],
    ["equal bounds", "150", "150"],
    ["current end", "100", "now"],
    ["default bounds", "", ""],
  ])("accepts %s in a single application", async (_name, from, to) => {
    const view = app("/runs/run/diagnostics?section=logs&from=100&to=200");
    await waitFor(() =>
      expect(view.container.querySelector("iframe")).not.toBeNull(),
    );
    openRange();
    fireEvent.change(screen.getByRole("textbox", { name: "开始时间" }), {
      target: { value: from },
    });
    fireEvent.change(screen.getByRole("textbox", { name: "结束时间" }), {
      target: { value: to },
    });
    fireEvent.click(screen.getByRole("button", { name: "应用时段" }));
    expect(screen.queryByRole("alert")).toBeNull();
    const url = new URL(view.container.querySelector("iframe")!.src);
    expect(url.searchParams.get("from")).toBe(from || "1");
    expect(url.searchParams.get("to")).toBe(to || "now");
    view.unmount();
    view.client.clear();
  });

  it("filters request evidence by status without changing metric scope and clears the old selected request", async () => {
    const view = app(
      "/runs/run/trace?trial=trial&from=100&to=200&selected_turn=turn",
    );
    await waitFor(() =>
      expect(
        view.fetch.mock.calls.some(([url]) =>
          url.pathname.endsWith("/timeline"),
        ),
      ).toBe(true),
    );
    const before = view.fetch.mock.calls.length;
    fireEvent.change(screen.getByRole("combobox", { name: "请求状态" }), {
      target: { value: "failed" },
    });
    await waitFor(() =>
      expect(
        view.fetch.mock.calls
          .slice(before)
          .some(
            ([url]) =>
              url.pathname.endsWith("/requests") &&
              url.searchParams.get("status") === "failed",
          ),
      ).toBe(true),
    );
    expect(
      view.fetch.mock.calls
        .slice(before)
        .some(
          ([url]) =>
            url.pathname.endsWith("/timeline") ||
            url.pathname.endsWith("/turn"),
        ),
    ).toBe(false);
    expect(
      view.fetch.mock.calls
        .slice(before)
        .some(([url]) => url.pathname.endsWith("/metrics")),
    ).toBe(false);
    const request = view.fetch.mock.calls
      .slice(before)
      .find(([url]) => url.pathname.endsWith("/requests"))![0];
    expect(Object.fromEntries(request.searchParams)).toMatchObject({
      trial: "trial",
      from: "100",
      to: "200",
      status: "failed",
    });
    view.unmount();
    view.client.clear();
  });

  it.each([
    { backend: "Tempo", grafanaUrl: "https://host/grafana", message: "请求 Trace 后端当前不可用" },
    { backend: "Grafana", grafanaUrl: null, message: "Grafana 当前不可用" },
  ])("keeps request facts available without Trace when $backend is unavailable", async ({
    backend,
    grafanaUrl,
    message,
  }) => {
    const view = app(
      "/runs/run/requests?selected_turn=turn&from=100&to=200",
      true,
      false,
      undefined,
      grafanaUrl,
      undefined,
      backend !== "Tempo",
      backend !== "Grafana",
    );
    await screen.findByLabelText("请求来源与用量");
    await screen.findByRole("table", { name: "执行记录" });
    expect(screen.getAllByText(message).length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: "查看请求链路" })).toBeNull();
    expect(
      screen.queryByRole("button", { name: "查看本次执行链路" }),
    ).toBeNull();
    expect(view.container.querySelector("iframe")).toBeNull();
  });

  it("opens Turn and Attempt Trace in the page and returns to the same detail", async () => {
    const view = app(
      "/runs/run/requests?selected_turn=turn&from=100&to=200",
      true,
    );
    await screen.findByRole("button", { name: "查看请求链路" });
    fireEvent.click(screen.getByRole("button", { name: "查看请求链路" }));
    let url = new URL(view.container.querySelector("iframe")!.src);
    expect(
      JSON.parse(url.searchParams.get("panes")!).workbench.queries[0].query,
    ).toBe("trace");
    expect(JSON.parse(url.searchParams.get("panes")!).workbench.range).toEqual({
      from: "100",
      to: "200",
    });
    expect(Object.fromEntries(url.searchParams)).toMatchObject({
      "var-run": "run",
      "var-trial": "trial",
      from: "100",
      to: "200",
    });
    expect(url.searchParams.has("var-session")).toBe(false);
    expect(url.searchParams.get("timezone")).toBe(
      Intl.DateTimeFormat().resolvedOptions().timeZone,
    );
    expect(
      JSON.parse(url.searchParams.get("panes")!).workbench.queries[0],
    ).toMatchObject({ query: "trace" });
    expect(screen.getByText(/Session 不是 Grafana 变量/)).toBeTruthy();
    expect(screen.getByText(/当前会话：session-1/)).toBeTruthy();
    expect(screen.queryByRole("table", { name: "执行记录" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "返回请求详情" }));
    expect(view.container.querySelector("iframe")).toBeNull();
    expect(screen.getByLabelText("页面地址").textContent).toContain(
      "selected_turn=turn",
    );
    fireEvent.click(
      await screen.findByRole("button", { name: "查看本次执行链路" }),
    );
    url = new URL(view.container.querySelector("iframe")!.src);
    expect(
      JSON.parse(url.searchParams.get("panes")!).workbench.queries[0].query,
    ).toBe("attempt-trace");
    expect(JSON.parse(url.searchParams.get("panes")!).workbench.range).toEqual({
      from: "100",
      to: "200",
    });
    expect(url.searchParams.has("var-session")).toBe(false);
    expect(view.container.querySelector("iframe")!.title).toContain(
      "第 2 条执行记录",
    );
    fireEvent.click(screen.getByRole("button", { name: "返回请求详情" }));
    expect(view.container.querySelector("iframe")).toBeNull();
    expect(screen.getByRole("heading", { name: "请求详情" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "查看请求链路" }));
    fireEvent.change(screen.getByRole("combobox", { name: "测试轮次" }), {
      target: { value: "trial" },
    });
    expect(view.container.querySelector("iframe")).toBeNull();
    await screen.findByRole("table", { name: "执行记录" });
    view.unmount();
    view.client.clear();
  });

  it("revokes an open Trace when the underlying request details expire", async () => {
    const view = app("/runs/run/requests?selected_turn=turn", true);
    fireEvent.click(
      await screen.findByRole("button", { name: "查看请求链路" }),
    );
    expect(view.container.querySelector("iframe")).not.toBeNull();
    view.fetch.mockImplementationOnce(
      async () => new Response('{"reason":"detail_expired"}', { status: 410 }),
    );
    fireEvent.click(screen.getByRole("button", { name: "刷新本页" }));
    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toContain("detail_expired"),
    );
    expect(view.container.querySelector("iframe")).toBeNull();
    view.unmount();
    view.client.clear();
  });

  it("opens all-trial monitoring on the selected range and does not invent a session variable", async () => {
    const view = app(
      "/runs/run/diagnostics?section=logs&from=100&to=200&session_id=session-9",
    );
    await waitFor(() =>
      expect(view.container.querySelector("iframe")).not.toBeNull(),
    );
    const url = new URL(view.container.querySelector("iframe")!.src);
    expect(url.pathname).toBe("/grafana/d/perf-run");
    expect(Object.fromEntries(url.searchParams)).toMatchObject({
      "var-run": "run",
      "var-trial": "$__all",
      from: "100",
      to: "200",
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      kiosk: "1",
      theme: "light",
    });
    expect(url.searchParams.has("var-session")).toBe(false);
    expect(screen.getByText(/Session 不是 Grafana 变量/)).toBeTruthy();
    expect(screen.getByText(/当前会话：session-9/)).toBeTruthy();
    view.unmount();
    view.client.clear();
  });

  it("keeps official results readable and does not mount Grafana when it is not configured", async () => {
    const view = app(
      "/runs/run/diagnostics?trial=trial&from=100&to=200",
      false,
      false,
      { start_ms: 100, end_ms: null },
      null,
    );
    expect(
      await screen.findByRole("img", { name: /service核心指标/ }),
    ).toBeTruthy();
    expect(screen.queryByText(/Session 不是 Grafana 变量/)).toBeNull();
    fireEvent.click(
      screen.getByText("高级诊断：完整 Grafana 看板", { exact: true }),
    );
    expect(
      await screen.findByText(
        "未配置 Grafana 地址。已保存的结果与请求证据仍可在工作台查看。",
      ),
    ).toBeTruthy();
    expect(screen.getByText(/Session 不是 Grafana 变量/)).toBeTruthy();
    expect(view.container.querySelector("iframe")).toBeNull();
    fireEvent.click(screen.getByRole("link", { name: "← 返回工作台" }));
    expect(await screen.findByRole("link", { name: "压测现场" })).toBeTruthy();
    expect(view.container.querySelector("iframe")).toBeNull();
    view.unmount();
    view.client.clear();
  });

  it("does not mount a missing backend and unloads diagnostic work while the tab is hidden", () => {
    const view = render(
      <DiagnosticFrame title="诊断" unavailable="未配置 Grafana 地址。" />,
    );
    expect(view.container.querySelector("iframe")).toBeNull();
    view.rerender(
      <DiagnosticFrame
        title="诊断"
        url="https://host/grafana/d/perf-run?var-run=run&theme=dark"
        unavailable="不可用"
      />,
    );
    const frame = view.container.querySelector("iframe")!;
    expect(frame).not.toBeNull();
    expect(Object.fromEntries(new URL(frame.src).searchParams)).toMatchObject({
      "var-run": "run",
      theme: "light",
      kiosk: "1",
    });
    expect(
      screen.getByText("首次打开请使用管理员提供的 Grafana 账号在下方登录。"),
    ).toBeTruthy();
    vi.spyOn(document, "hidden", "get").mockReturnValue(true);
    fireEvent(document, new Event("visibilitychange"));
    expect(view.container.querySelector("iframe")).toBeNull();
    expect(screen.getByText("页面暂未显示，已暂停加载监控。")).toBeTruthy();
    vi.spyOn(document, "hidden", "get").mockReturnValue(false);
    fireEvent(document, new Event("visibilitychange"));
    expect(view.container.querySelector("iframe")).not.toBeNull();
  });

  it("reports a slow frame, treats load as document completion and allows a deliberate reload", async () => {
    vi.useFakeTimers();
    const view = render(
      <DiagnosticFrame
        title="诊断"
        url="https://host/grafana/d/perf-run"
        unavailable="不可用"
      />,
    );
    const frame = view.container.querySelector("iframe")!;
    await act(() => vi.advanceTimersByTimeAsync(15_000));
    expect(
      screen.getByText("监控页面仍在加载，可稍候或重新加载。"),
    ).toBeTruthy();
    fireEvent.load(frame);
    expect(screen.queryByRole("status")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "重新加载监控页面" }));
    expect(view.container.querySelector("iframe")).not.toBe(frame);
    expect(screen.getByText("正在加载运行监控…")).toBeTruthy();
  });
});
