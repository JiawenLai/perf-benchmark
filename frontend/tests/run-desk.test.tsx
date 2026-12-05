import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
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
import Run from "../src/pages/Run";
import RunDetail from "../src/pages/RunDetail";
import WorkbenchShell from "../src/platform/WorkbenchShell";

vi.mock("../src/Plot", () => ({
  default: ({ title }: { title: string }) => (
    <div
      data-testid={title === "目标与实际负载" ? "load-trend" : "time-plot"}
    />
  ),
}));
vi.mock("../src/MetricExplorer", () => ({
  default: ({ controls }: { controls: import("react").ReactNode }) => (
    <div data-testid="result-overview">{controls}</div>
  ),
}));
vi.mock("../src/ResultDashboard", () => ({
  default: ({ presentation }: { presentation?: "support" }) => (
    <div
      data-testid={
        presentation === "support" ? "result-support" : "result-full"
      }
    />
  ),
}));

const clients: QueryClient[] = [];
beforeAll(async () => {
  // Navigation tests exercise rendering and data scope, not lazy module loading latency.
  await import("../src/ResultDashboard");
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

function LocationProbe() {
  const location = useLocation();
  return (
    <output aria-label="页面地址">{location.pathname + location.search}</output>
  );
}

function desk({
  status = "succeeded",
  route = "/runs/run",
  grafana = "https://host/grafana",
  deferRun = false,
  observer = false,
  stages = [] as Record<string, unknown>[],
  liveMetrics = false,
} = {}) {
  vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  const observers = new Map<IntersectionObserverCallback, Element>();
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(private callback: IntersectionObserverCallback) {}
      observe(target: Element) {
        observers.set(this.callback, target);
        if (!observer)
          this.callback(
            [{ isIntersecting: true, target } as IntersectionObserverEntry],
            {} as IntersectionObserver,
          );
      }
      disconnect() {
        observers.delete(this.callback);
      }
    },
  );
  let finishRun: (() => void) | undefined;
  const runReady = deferRun
    ? new Promise<void>((resolve) => {
        finishRun = resolve;
      })
    : Promise.resolve();
  const fetch = vi.fn(async (url: URL) => {
    let body: object = { items: [] };
    if (url.pathname === "/api/runs/run") {
      await runReady;
      body = {
        items: [
          {
            id: "run",
            name: "Desk test",
            status,
            start_ms: 100,
            end_ms: status === "running" ? null : 200,
            run_url: "/d/perf-run?var-run=run&from=100&to=200",
            monitoring_target_kinds: ["engines"],
            trend_status: "available",
          },
        ],
      };
    } else if (url.pathname.endsWith("/trials")) {
      body = {
        items: [1, 2].map((n) => ({
          trial_id: `trial-${n}`,
          name: `Trial ${n}`,
          ordinal: n - 1,
          status,
          load_profile: { mode: "closed_loop", target_concurrency: n },
          resource_limits: {},
        })),
      };
    } else if (url.pathname.endsWith("/metrics") && liveMetrics) {
      const preview =
        status === "running" &&
        url.searchParams.get("preview") === "scene" &&
        url.searchParams.get("window") === "overall" &&
        url.searchParams.get("trial") === "trial-1";
      const final = status === "succeeded";
      const finalValue =
        url.searchParams.get("window") === "last30s" ? 0.3 : 0.25;
      body = {
        preview,
        state: final ? "final" : "in_progress",
        items:
          preview || final
            ? [
                {
                  scope: "trial",
                  scope_id: "trial-1",
                  metric: "ttft",
                  statistic: "p90",
                  value: final ? finalValue : 0.14,
                  unit: "s",
                  availability: "available",
                },
              ]
            : [],
      };
    } else if (url.pathname.endsWith("/metrics")) {
      body = {
        state: "final",
        items: [1, 2].map((n) => ({
          scope: "trial",
          scope_id: `trial-${n}`,
          metric: "ttft",
          statistic: "p99",
          value: n,
          unit: "ms",
          availability: "available",
        })),
      };
    } else if (url.pathname.endsWith("/stages")) {
      body = { items: stages };
    } else if (url.pathname.endsWith("/windows")) {
      body = { items: [{ window: "overall" }, { window: "last30s" }] };
    } else if (url.pathname.endsWith("/requests")) {
      body = {
        items: [{ turn_id: "turn", trial_id: "trial-1", status: "succeeded" }],
        total: 1,
      };
    } else if (url.pathname.endsWith("/turn")) {
      body = {
        items: [{ turn_id: "turn", trial_id: "trial-1", status: "succeeded" }],
      };
    } else if (url.pathname.endsWith("/request-top")) {
      body = {
        items: [
          {
            turn_id: "turn",
            request: "Slow request",
            status: "succeeded",
            input_tokens: 16,
            output_tokens: 8,
            cached_tokens: null,
            metrics: [
              {
                metric: "e2e",
                statistic: "value",
                value: 80,
                unit: "ms",
                availability: "available",
              },
            ],
          },
        ],
      };
    } else if (url.pathname.endsWith("/monitor")) {
      body = {
        items: [
          {
            group: "service",
            name: "推理服务",
            state: "not_configured",
            series: [],
          },
          { group: "gpu", name: "GPU", state: "no_samples", series: [] },
          {
            group: "client",
            name: "工具自身",
            state: "not_configured",
            series: [],
          },
        ],
      };
    }
    return new Response(JSON.stringify(body));
  });
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  clients.push(client);
  const settings = { control_enabled: false, grafana_url: grafana || null };
  const view = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[route]}>
        <WorkbenchShell focused>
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
              element={
                <RunDetail key="trace" kind="trace" settings={settings} />
              }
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
          </Routes>
        </WorkbenchShell>
        <LocationProbe />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return {
    ...view,
    fetch,
    client,
    finishRun: () => finishRun?.(),
    completeRun: () => {
      status = "succeeded";
      client.setQueryData<{ items: Record<string, unknown>[] }>(
        ["api", "/api/runs/run"],
        (data) =>
          data && { items: data.items.map((item) => ({ ...item, status })) },
      );
    },
    urls: (operation: string) =>
      fetch.mock.calls
        .map(([url]) => url)
        .filter((url) => url.pathname.endsWith("/" + operation)),
    intersect: (isIntersecting: boolean) =>
      act(() =>
        [...observers].forEach(([callback, target]) =>
          callback(
            [{ isIntersecting, target } as IntersectionObserverEntry],
            {} as IntersectionObserver,
          ),
        ),
      ),
  };
}

describe("workbench top Back navigation", () => {
  it.each([
    [
      "/runs/run/results?panel=scene&trial=trial-1&window=last30s&from=100&to=200",
      "/runs",
    ],
    [
      "/runs/run/trace?panel=scene&trial=trial-1&from=100&to=200&selected_turn=turn&timeline_page=2&source=%2Fexplore",
      "/runs",
    ],
    [
      "/runs/run/diagnostics?trial=trial-2&from=100&to=now&section=gpu&source=%2Fd%2Ffoo&selected_turn=turn",
      "/runs",
    ],
    [
      "/runs/run/requests?panel=scene&trial=trial-1&from=100&to=200&selected_turn=turn&offset=50&page_size=25&attempt_offset=10",
      "/runs",
    ],
    ["/runs/run/trace?section=gpu&source=%2Fexplore&timeline_page=2", "/runs"],
    ["/runs/run?panel=scene&trial=trial-1&from=100&to=200", "/runs"],
    ["/runs?sort=created_at&status=failed", "/dashboard"],
    ["/settings?view=results", "/dashboard"],
    ["/compare?baseline=run&candidate=other", "/dashboard"],
  ])("returns from %s to its parent workspace", (route, expected) => {
    render(
      <MemoryRouter initialEntries={[route]}>
        <WorkbenchShell focused>
          <p>当前工作区</p>
        </WorkbenchShell>
        <LocationProbe />
      </MemoryRouter>,
    );
    const back = screen.getByRole("link", {
      name: expected === "/runs" ? "返回任务中心" : "返回首页",
    });
    expect(back).toHaveAttribute("href", expected);
    fireEvent.click(back);
    expect(screen.getByLabelText("页面地址").textContent).toBe(expected);
  });
});

describe("benchmark task page navigation", () => {
  it("shows the selected Trial's live overview only for the overall scene window", async () => {
    desk({
      status: "running",
      route: "/runs/run?panel=scene&trial=trial-1&from=100&to=200",
      liveMetrics: true,
    });
    const overview = within(
      await screen.findByRole("region", { name: "关键性能指标" }),
    );
    expect(await overview.findByText("140.00")).toBeInTheDocument();
    expect(overview.getByText("实时预览")).toBeInTheDocument();
    fireEvent.change(overview.getByRole("combobox", { name: "统计范围" }), {
      target: { value: "last30s" },
    });
    await waitFor(() => expect(overview.queryByText("140.00")).toBeNull());
    expect(overview.queryByText("实时预览")).toBeNull();
  });

  it("uses the formal query immediately on returning to a scene after the Run has finished", async () => {
    const view = desk({
      status: "running",
      route: "/runs/run?panel=scene&trial=trial-1",
      liveMetrics: true,
    });
    const scene = await screen.findByRole("region", { name: "现场监控内容" });
    expect(await within(scene).findByText("实时预览")).toBeInTheDocument();
    view.client.setQueryData(
      ["api", "/api/runs/run/metrics?trial=trial-1&window=last30s"],
      { items: [], state: "in_progress" },
    );

    fireEvent.click(screen.getByRole("link", { name: "测试结果" }));
    await screen.findByTestId("result-overview");
    await act(async () => view.completeRun());
    view.fetch.mockClear();
    fireEvent.click(screen.getByRole("link", { name: "压测现场" }));

    const finishedScene = await screen.findByRole("region", {
      name: "现场监控内容",
    });
    expect(within(finishedScene).queryByText("实时预览")).toBeNull();
    expect(
      await within(finishedScene).findByText("250.00"),
    ).toBeInTheDocument();
    const overview = within(
      within(finishedScene).getByRole("region", { name: "关键性能指标" }),
    );
    fireEvent.change(overview.getByRole("combobox", { name: "统计范围" }), {
      target: { value: "last30s" },
    });
    expect(await overview.findByText("300.00")).toBeInTheDocument();
    expect(
      view.urls("metrics").some((url) => url.searchParams.has("preview")),
    ).toBe(false);
  });

  it("shows a succeeded Scene's recorded stage timings directly and preserves its scope", async () => {
    const route =
      "/runs/run?panel=scene&trial=trial-1&window=last30s&from=100&to=200";
    desk({
      route,
      stages: [{ stage: "exporter", status: "completed", duration_s: 0.75 }],
    });
    await screen.findByRole("region", { name: "测试过程监控" });
    const stages = screen.getByRole("region", { name: "运行阶段" });
    expect(
      within(stages).getByRole("heading", { name: "准备数据" }),
    ).toBeVisible();
    expect(
      within(stages).getByRole("heading", { name: "执行测试" }),
    ).toBeVisible();
    const facts = screen.getByRole("region", { name: "收尾结果阶段详情" });
    expect(within(facts).getByText("导出报告")).toBeVisible();
    expect(await within(facts).findByText("0.75 s")).toBeVisible();
    expect(screen.getByLabelText("页面地址")).toHaveTextContent(route);
  });
  it.each(["running", "failed", "cancelled"])(
    "keeps the %s Scene lifecycle visible for inspection",
    async (status) => {
      desk({
        status,
        route: "/runs/run?panel=scene&trial=trial-1",
        stages: [{ stage: "exporter", status: "failed", duration_s: 0.75 }],
      });
      const stages = await screen.findByRole("region", { name: "运行阶段" });
      expect(stages).toBeVisible();
      expect(within(stages).queryByRole("button")).not.toBeInTheDocument();
      const facts = screen.getByRole("region", { name: "收尾结果阶段详情" });
      expect(await within(facts).findByText("0.75 s")).toBeVisible();
      expect(facts).toHaveTextContent("失败");
    },
  );
  it("shows lifecycle records when a succeeded Scene becomes failed without changing its URL scope", async () => {
    const route = "/runs/run?panel=scene&trial=trial-1&from=100&to=200";
    const view = desk({ route });
    await screen.findByRole("region", { name: "测试过程监控" });
    const stages = screen.getByRole("region", { name: "运行阶段" });
    expect(stages).toBeVisible();
    await act(async () => {
      const previous = view.client.getQueryData<{
        items: Record<string, unknown>[];
      }>(["api", "/api/runs/run"])!;
      view.client.setQueryData(["api", "/api/runs/run"], {
        ...previous,
        items: [{ ...previous.items[0], status: "failed" }],
      });
    });
    expect(await screen.findByText(/仅保留已保存的结果/)).toBeVisible();
    expect(screen.getByRole("region", { name: "运行阶段" })).toBe(stages);
    expect(screen.getByLabelText("页面地址")).toHaveTextContent(route);
  });
  it("uses page links for scene and results instead of a nested stage tab bar", async () => {
    desk({ status: "running", route: "/runs/run?trial=trial-1" });
    await screen.findByRole("region", { name: "测试过程监控" });
    expect(
      screen.queryByRole("tablist", { name: "主舞台视图" }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "测试结果" })).toHaveAttribute(
      "href",
      "/runs/run/results?trial=trial-1",
    );
    expect(
      screen.getByRole("heading", { name: "压测现场" }),
    ).toBeInTheDocument();
  });
  it.each(["succeeded", "failed", "cancelled"])(
    "defaults %s to final results only after the Run status arrives",
    async (status) => {
      const view = desk({ status, deferRun: true });
      await waitFor(() => expect(view.fetch).toHaveBeenCalled());
      expect(screen.getByText("正在读取测试状态…")).toBeInTheDocument();
      expect(screen.queryByTestId("time-plot")).not.toBeInTheDocument();
      expect(view.urls("series")).toHaveLength(0);
      expect(view.urls("request-top")).toHaveLength(0);
      await act(async () => view.finishRun());
      await screen.findByTestId("result-overview");
      expect(
        within(screen.getByRole("navigation", { name: "任务页面" })).getByRole(
          "link",
          { name: "测试结果" },
        ),
      ).toHaveAttribute("aria-current", "page");
      expect(view.urls("series")).toHaveLength(0);
      expect(view.urls("requests")).toHaveLength(0);
      expect(
        screen.queryByRole("region", { name: "请求与资源诊断摘要" }),
      ).not.toBeInTheDocument();
    },
  );

  it.each(["created", "running"])(
    "defaults an active %s Run to the live scene",
    async (status) => {
      const view = desk({ status, observer: true });
      await screen.findByRole("region", { name: "测试过程监控" });
      expect(view.urls("series")).toHaveLength(0);
      expect(screen.queryByTestId("time-plot")).not.toBeInTheDocument();
      view.intersect(true);
      await waitFor(() =>
        expect(screen.getAllByTestId("time-plot")).toHaveLength(6),
      );
      expect(
        within(screen.getByRole("navigation", { name: "任务页面" })).getByRole(
          "link",
          { name: "压测现场" },
        ),
      ).toHaveAttribute("aria-current", "page");
      expect(screen.queryByTestId("result-overview")).not.toBeInTheDocument();
      expect(view.urls("series")).toHaveLength(12);
      expect(view.urls("stages")).toHaveLength(1);
      expect(
        new Set(
          view.urls("series").map((url) => url.searchParams.get("metric")),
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
      fireEvent.click(screen.getByText("请求与资源诊断", { exact: true }));
      await screen.findByRole("region", { name: "请求与资源诊断摘要" });
      expect(
        screen.getByRole("heading", { name: /^请求 Top 5/ }),
      ).toBeInTheDocument();
      for (const name of ["推理服务监控", "GPU / NPU监控", "工具自身监控"])
        expect(screen.getByRole("region", { name })).toBeInTheDocument();
    },
  );

  it("keeps an explicit scene choice for a completed Run", async () => {
    const view = desk({
      route: "/runs/run?panel=scene&trial=trial-2&from=100&to=200",
    });
    await waitFor(() =>
      expect(screen.getAllByTestId("time-plot")).toHaveLength(6),
    );
    expect(screen.queryByTestId("result-overview")).not.toBeInTheDocument();
    expect(
      view
        .urls("series")
        .every((url) => url.searchParams.get("trial") === "trial-2"),
    ).toBe(true);
    expect(
      screen.queryByRole("button", { name: "暂停更新" }),
    ).not.toBeInTheDocument();
  });

  it("restores scene metrics and statistics from the URL after switching views", async () => {
    desk({ route: "/runs/run?panel=scene&trial=trial-2" });
    const first = await screen.findByRole("combobox", { name: "监控指标 1" });
    fireEvent.change(first, { target: { value: "e2e" } });
    fireEvent.change(screen.getByRole("combobox", { name: "监控分布曲线" }), {
      target: { value: "p90" },
    });
    const fourth = await screen.findByRole("combobox", { name: "监控指标 4" });
    fireEvent.change(fourth, { target: { value: "input_tokens" } });
    expect(screen.getByLabelText("页面地址").textContent).toContain(
      "scene_statistics=p90",
    );
    fireEvent.click(
      within(screen.getByRole("navigation", { name: "任务页面" })).getByRole(
        "link",
        { name: "测试结果" },
      ),
    );
    await screen.findByTestId("result-overview");
    fireEvent.click(
      within(screen.getByRole("navigation", { name: "任务页面" })).getByRole(
        "link",
        { name: "压测现场" },
      ),
    );
    expect(
      await screen.findByRole("combobox", { name: "监控指标 1" }),
    ).toHaveValue("e2e");
    expect(screen.getByRole("combobox", { name: "监控指标 4" })).toHaveValue(
      "input_tokens",
    );
    expect(screen.getByRole("combobox", { name: "监控分布曲线" })).toHaveValue(
      "p90",
    );
    fireEvent.click(screen.getByRole("button", { name: "恢复已保存配置" }));
    expect(screen.getByRole("combobox", { name: "监控指标 1" })).toHaveValue(
      "ttft",
    );
    expect(screen.getByRole("combobox", { name: "监控指标 4" })).toHaveValue(
      "itl",
    );
    expect(screen.getByRole("combobox", { name: "监控分布曲线" })).toHaveValue(
      "am,p90",
    );
  });

  it("loads diagnostic summaries only in the viewport and preserves scope across page navigation", async () => {
    const view = desk({
      observer: true,
      route: "/runs/run?trial=trial-1&from=100&to=200",
    });
    await screen.findByTestId("result-overview");
    expect(
      screen.queryByRole("region", { name: "请求与资源诊断摘要" }),
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByText("请求与资源诊断", { exact: true }));
    await screen.findByRole("region", { name: "请求与资源诊断摘要" });
    const navigation = screen.getByRole("navigation", { name: "任务页面" });
    expect(within(navigation).getAllByRole("link")).toHaveLength(4);
    expect(screen.getByRole("link", { name: "完整 Trace ↗" })).toHaveAttribute(
      "href",
      "/runs/run/trace?trial=trial-1&from=100&to=200",
    );
    expect(
      screen.queryByRole("tablist", { name: "主舞台视图" }),
    ).not.toBeInTheDocument();
    expect(view.urls("request-top")).toHaveLength(0);
    expect(view.urls("monitor")).toHaveLength(0);
    view.intersect(true);
    const slowRequest = await screen.findByRole("link", {
      name: /^Slow request，E2E 80\.00 ms/,
    });
    expect(slowRequest).toHaveAttribute(
      "title",
      expect.stringContaining("输入/输出: 16 / 8 · 缓存 token: —"),
    );
    for (const operation of ["request-top", "monitor"]) {
      expect(view.urls(operation)).toHaveLength(1);
      expect(
        Object.fromEntries(view.urls(operation)[0].searchParams),
      ).toMatchObject({ trial: "trial-1", from: "100", to: "200" });
    }
    expect(view.urls("monitor")[0].searchParams.has("group")).toBe(false);
    fireEvent.click(screen.getByRole("tab", { name: "图表总览" }));
    await screen.findByTestId("result-full");
    expect(
      screen.queryByRole("region", { name: "请求与资源诊断摘要" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByTestId("time-plot")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("link", { name: "压测现场" }));
    await screen.findByRole("region", { name: "测试过程监控" });
    expect(screen.getByLabelText("页面地址").textContent).toBe(
      "/runs/run?trial=trial-1&from=100&to=200&panel=scene",
    );
    fireEvent.click(screen.getByText("请求与资源诊断", { exact: true }));
    await screen.findByRole("region", { name: "请求与资源诊断摘要" });
    view.intersect(false);
    const before = view.fetch.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: /Trial 2/ }));
    await waitFor(() =>
      expect(screen.getByLabelText("页面地址").textContent).toContain(
        "trial=trial-2",
      ),
    );
    expect(
      view.fetch.mock.calls
        .slice(before)
        .some(([url]) => /\/(request-top|monitor)$/.test(url.pathname)),
    ).toBe(false);
    view.intersect(true);
    await waitFor(() =>
      expect(view.urls("monitor").at(-1)?.searchParams.get("trial")).toBe(
        "trial-2",
      ),
    );
    expect(view.container.querySelector("iframe")).toBeNull();
  });

  it("opens full results and full Trace through their links with the exact scope and clears stale selection on Trial change", async () => {
    const query =
      "panel=results&trial=trial-1&from=100&to=200&window=last30s&statistics=am%2Cp99&selected_turn=turn&timeline_page=2";
    const view = desk({ route: "/runs/run?" + query, observer: true });
    await screen.findByTestId("result-overview");
    fireEvent.click(screen.getByRole("tab", { name: "图表总览" }));
    await screen.findByTestId("result-full");
    expect(screen.getByLabelText("页面地址").textContent).toBe(
      "/runs/run?" + query + "&result_view=charts",
    );
    expect(
      screen.queryByRole("region", { name: "请求与资源诊断摘要" }),
    ).not.toBeInTheDocument();
    expect(view.urls("series")).toHaveLength(0);
    fireEvent.click(screen.getByRole("tab", { name: "轮次分析" }));
    await screen.findByTestId("result-overview");
    expect(screen.queryByTestId("result-full")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("link", { name: "压测现场" }));
    await screen.findByRole("region", { name: "测试过程监控" });
    const traceQuery = "trial=trial-1&from=100&to=200";
    fireEvent.click(screen.getByText("请求与资源诊断", { exact: true }));
    const trace = await screen.findByRole("link", { name: "完整 Trace ↗" });
    // Settle the scene's visibility-gated reads before measuring navigation.
    view.intersect(true);
    await waitFor(() => {
      for (const operation of ["series", "monitor", "request-top"])
        expect(view.urls(operation).length).toBeGreaterThan(0);
      expect(view.client.isFetching()).toBe(0);
    });
    const before = view.fetch.mock.calls.length;
    fireEvent.click(trace);
    expect(screen.getByLabelText("页面地址").textContent).toBe(
      "/runs/run/trace?" + traceQuery,
    );
    await screen.findByRole("heading", { name: "请求与 Trace" });
    expect(view.urls("timeline")).toHaveLength(0);
    expect(
      view.fetch.mock.calls
        .slice(before)
        .map(([url]) => url)
        .filter((url) =>
          /\/(series|metrics|windows|monitor|request-top)$/.test(url.pathname),
        )
        .map((url) => url.pathname + url.search),
    ).toEqual([]);
    fireEvent.click(screen.getByText("轮次与精确时段", { exact: true }));
    fireEvent.change(screen.getByRole("combobox", { name: "测试轮次" }), {
      target: { value: "trial-2" },
    });
    await waitFor(() =>
      expect(view.urls("requests").at(-1)?.searchParams.get("trial")).toBe(
        "trial-2",
      ),
    );
    const location = screen.getByLabelText("页面地址").textContent!;
    expect(location).not.toContain("selected_turn");
    expect(location).not.toContain("timeline_page");
    expect(location).toContain("from=100&to=200");
    expect(
      screen.queryByRole("group", { name: "当前选择的请求" }),
    ).not.toBeInTheDocument();
  });

  it("opens scoped monitoring without unrelated result reads and returns to a frame-free desk when Grafana is missing", async () => {
    const view = desk({
      grafana: "",
      route: "/runs/run?trial=trial-2&from=100&to=200",
      observer: true,
    });
    await screen.findByTestId("result-overview");
    fireEvent.click(screen.getByText("请求与资源诊断", { exact: true }));
    await screen.findByRole("region", { name: "推理服务监控" });
    view.intersect(true);
    await waitFor(() => {
      expect(view.urls("request-top")).toHaveLength(1);
      expect(view.urls("monitor")).toHaveLength(1);
      expect(view.client.isFetching()).toBe(0);
    });
    const before = view.fetch.mock.calls.length;
    fireEvent.click(
      within(screen.getByRole("region", { name: "推理服务监控" })).getByRole(
        "link",
        { name: "展开 ↗" },
      ),
    );
    expect(screen.getByLabelText("页面地址").textContent).toBe(
      "/runs/run/diagnostics?trial=trial-2&from=100&to=200&section=service",
    );
    await screen.findByRole("region", { name: "推理服务监控" });
    await screen.findByText(
      "未配置 Grafana 地址。已保存的结果与请求证据仍可在工作台查看。",
    );
    expect(view.container.querySelector("iframe")).toBeNull();
    expect(screen.queryByTestId("result-overview")).not.toBeInTheDocument();
    await waitFor(() =>
      expect(
        view.urls("monitor").map((url) => Object.fromEntries(url.searchParams)),
      ).toEqual([
        { trial: "trial-2", from: "100", to: "200" },
        { trial: "trial-2", from: "100", to: "200", group: "service" },
      ]),
    );
    expect(
      view.fetch.mock.calls
        .slice(before)
        .map(([url]) => url)
        .filter((url) =>
          /\/(series|metrics|windows|request-top)$/.test(url.pathname),
        )
        .map((url) => url.pathname + url.search),
    ).toEqual([]);
    fireEvent.click(screen.getByRole("link", { name: "返回测试结果" }));
    await screen.findByTestId("result-overview");
    expect(screen.getByLabelText("页面地址").textContent).toBe(
      "/runs/run?trial=trial-2&from=100&to=200&panel=results",
    );
    expect(view.container.querySelector("iframe")).toBeNull();
  });

  it("opens native resource monitoring from the scene when Grafana is unavailable", async () => {
    const view = desk({
      grafana: "",
      route: "/runs/run?panel=scene&trial=trial-2&from=100&to=200",
    });
    fireEvent.click(
      await screen.findByRole("button", {
        name: "查看服务与 GPU / NPU 监控 →",
      }),
    );
    await screen.findByRole("region", { name: "推理服务监控" });
    expect(screen.getByLabelText("页面地址").textContent).not.toContain(
      "source=",
    );
    expect(view.container.querySelector("iframe")).toBeNull();
  });

  it("applies a Trace time draft atomically and clears the previous request and pagination", async () => {
    const view = desk({
      route:
        "/runs/run/trace?trial=trial-1&from=100&to=200&selected_turn=turn&timeline_page=2&source=old-trace",
    });
    await waitFor(() =>
      expect(view.urls("timeline").length).toBeGreaterThan(0),
    );
    fireEvent.click(screen.getByText("轮次与精确时段", { exact: true }));
    const before = view.fetch.mock.calls.length;
    fireEvent.change(screen.getByRole("textbox", { name: "开始时间" }), {
      target: { value: "150" },
    });
    fireEvent.change(screen.getByRole("textbox", { name: "结束时间" }), {
      target: { value: "180" },
    });
    expect(view.fetch.mock.calls.length).toBe(before);
    expect(screen.getByLabelText("页面地址").textContent).toContain(
      "from=100&to=200",
    );
    fireEvent.click(screen.getByRole("button", { name: "应用时段" }));
    await waitFor(() =>
      expect(view.urls("requests").at(-1)?.searchParams.get("from")).toBe(
        "150",
      ),
    );
    expect(screen.getByLabelText("页面地址").textContent).toBe(
      "/runs/run/trace?trial=trial-1&from=150&to=180",
    );
    const reads = view.fetch.mock.calls.slice(before).map(([url]) => url);
    expect(
      reads
        .filter((url) => url.pathname.endsWith("/requests"))
        .every(
          (url) =>
            url.searchParams.get("from") === "150" &&
            url.searchParams.get("to") === "180",
        ),
    ).toBe(true);
    expect(
      reads.some((url) =>
        /\/(timeline|turn|series|metrics)$/.test(url.pathname),
      ),
    ).toBe(false);
  });
});
