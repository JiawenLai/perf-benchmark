import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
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
import {
  MemoryRouter,
  Route,
  Routes,
  useLocation,
  useNavigate,
} from "react-router-dom";
import Run from "../src/pages/Run";

vi.mock("../src/D3Chart", () => ({
  default: () => <div data-testid="dashboard-chart" />,
}));
vi.mock("../src/RunScene", () => ({
  default: () => <div data-testid="run-scene" />,
}));
vi.mock("../src/SceneCharts", () => ({
  SceneMetricPreview: () => <div />,
  RunLoadView: () => <div data-testid="load-view" />,
}));

const RUN = {
  items: [
    {
      id: "run",
      name: "Results fixture",
      status: "succeeded",
      succeeded_turns: 12,
    },
  ],
};
const TRIALS = {
  items: [
    {
      trial_id: "trial-1",
      name: "First trial",
      ordinal: 0,
      status: "succeeded",
      load_profile: { target_concurrency: 1 },
    },
  ],
};
const metrics = (inputTokens = 32) => ({
  state: "final",
  items: [
    {
      metric: "input_tokens",
      statistic: "am",
      value: inputTokens,
      unit: "tokens",
    },
    { metric: "e2e", statistic: "p99", value: 10, unit: "ms" },
    {
      metric: "workload_rps",
      statistic: "value",
      value: 2,
      unit: "requests/s",
    },
  ].map((row) => ({
    ...row,
    scope: "trial",
    scope_id: "trial-1",
    availability: "available",
    state: "final",
  })),
});
const reply = (body: object, status = 200) =>
  new Response(JSON.stringify(body), { status });
function deferred() {
  let resolve!: (response: Response) => void;
  const promise = new Promise<Response>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

function backend(
  overrides: Record<string, () => Response | Promise<Response>> = {},
) {
  const responses: Record<string, () => Response | Promise<Response>> = {
    run: () => reply(RUN),
    trials: () => reply(TRIALS),
    metrics: () => reply(metrics()),
    windows: () =>
      reply({ items: [{ window: "overall" }, { window: "last30s" }] }),
    ...overrides,
  };
  vi.stubGlobal(
    "fetch",
    vi.fn((url: URL, options: RequestInit = {}) => {
      const operation =
        url.pathname === "/api/runs/run"
          ? "run"
          : url.pathname.split("/").at(-1)!;
      return new Promise<Response>((resolve, reject) => {
        const abort = () => reject(new DOMException("Aborted", "AbortError"));
        options.signal?.addEventListener("abort", abort, { once: true });
        Promise.resolve(responses[operation]?.() ?? reply({ items: [] })).then(
          (response) => {
            options.signal?.removeEventListener("abort", abort);
            resolve(response);
          },
          reject,
        );
        if (options.signal?.aborted) abort();
      });
    }),
  );
  return responses;
}

function NavigationProbe() {
  const location = useLocation();
  const navigate = useNavigate();
  return (
    <>
      <output aria-label="页面地址">
        {location.pathname + location.search}
      </output>
      <button onClick={() => navigate(-1)}>历史后退</button>
      <button onClick={() => navigate(1)}>历史前进</button>
    </>
  );
}

const clients: QueryClient[] = [];
function page(route = "/runs/run/results", control = false) {
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false, staleTime: Infinity, gcTime: Infinity },
    },
  });
  clients.push(client);
  const view = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[route]}>
        <Routes>
          <Route path="/runs" element={<h1>测试列表</h1>} />
          <Route
            path="/runs/:runId"
            element={
              <Run
                key="desk"
                settings={{ control_enabled: control, grafana_url: null }}
              />
            }
          />
          <Route
            path="/runs/:runId/results"
            element={
              <Run
                key="results"
                fullResults
                settings={{ control_enabled: control, grafana_url: null }}
              />
            }
          />
        </Routes>
        <NavigationProbe />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...view, client };
}

beforeEach(() => {
  // Keep the test's explicit refresh separate from the terminal-run visibility refresh.
  vi.spyOn(document, "hidden", "get").mockReturnValue(true);
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(private callback: IntersectionObserverCallback) {}
      observe(target: Element) {
        this.callback(
          [{ target, isIntersecting: true } as IntersectionObserverEntry],
          this as unknown as IntersectionObserver,
        );
      }
      disconnect() {}
    },
  );
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

describe("Run result loading and navigation", () => {
  it.each([
    { name: "测试结果", panel: "results", status: "running" },
    { name: "压测现场", panel: "scene", status: "succeeded" },
  ])(
    "keeps page navigation available before Run loads and preserves the selected $name destination",
    async ({ name, panel, status }) => {
      const run = deferred();
      backend({ run: () => run.promise });
      page("/runs/run?trial=trial-1&window=last30s&from=100&to=200");
      const navigation = screen.getByRole("navigation", { name: "任务页面" });
      fireEvent.click(within(navigation).getByRole("link", { name }));
      expect(screen.getByRole("link", { name })).toHaveAttribute(
        "aria-current",
        "page",
      );
      expect(screen.getByText("正在读取测试状态…")).toBeInTheDocument();
      expect(screen.queryByTestId("run-scene")).not.toBeInTheDocument();
      expect(screen.queryByTestId("dashboard-chart")).not.toBeInTheDocument();
      expect(
        Object.fromEntries(
          new URLSearchParams(
            screen.getByLabelText("页面地址").textContent!.split("?")[1],
          ),
        ),
      ).toEqual({
        trial: "trial-1",
        window: "last30s",
        from: "100",
        to: "200",
        ...(panel === "scene" ? { panel: "scene" } : {}),
      });
      expect(screen.getByLabelText("页面地址").textContent).toMatch(
        panel === "scene" ? /^\/runs\/run\?/ : /^\/runs\/run\/results\?/,
      );
      await act(async () => {
        run.resolve(reply({ items: [{ ...RUN.items[0], status }] }));
      });
      if (panel === "scene") await screen.findByTestId("run-scene");
      else await screen.findAllByTestId("dashboard-chart");
      expect(screen.getByRole("link", { name })).toHaveAttribute(
        "aria-current",
        "page",
      );
    },
  );

  it("keeps result navigation available while the Run is loading", async () => {
    const run = deferred();
    backend({ run: () => run.promise });
    page();
    fireEvent.click(screen.getByRole("tab", { name: "指标统计" }));
    fireEvent.change(screen.getByRole("combobox", { name: "指标分组" }), {
      target: { value: "tokens" },
    });
    expect(
      screen.getByRole("tabpanel", { name: "指标统计" }),
    ).toHaveTextContent("正在读取测试状态…");
    expect(screen.queryByTestId("dashboard-chart")).not.toBeInTheDocument();
    await act(async () => {
      run.resolve(reply(RUN));
    });
    await screen.findByRole("button", { name: /32 tokens，查看数据说明/ });
    expect(screen.getByRole("combobox", { name: "指标分组" })).toHaveValue(
      "tokens",
    );
  });

  it.each(["/runs/run?panel=results", "/runs/run/results"])(
    "waits for each initial result query before presenting %s",
    async (route) => {
      const run = deferred();
      const trials = deferred();
      const values = deferred();
      backend({
        run: () => run.promise,
        trials: () => trials.promise,
        metrics: () => values.promise,
      });
      page(route);
      expect(screen.getByText("正在读取测试状态…")).toBeInTheDocument();
      expect(screen.queryByText("不可用")).not.toBeInTheDocument();
      expect(screen.queryByText("尚未保存轮次结果。")).not.toBeInTheDocument();
      await act(async () => {
        run.resolve(reply(RUN));
      });
      await screen.findByRole("heading", { name: "Results fixture" });
      expect(
        screen.getAllByText("正在读取轮次与统计结果…").length,
      ).toBeGreaterThan(0);
      expect(screen.queryByText("不可用")).not.toBeInTheDocument();
      expect(screen.queryByText("尚未保存轮次结果。")).not.toBeInTheDocument();
      await act(async () => {
        trials.resolve(reply(TRIALS));
      });
      expect(
        screen.getAllByText("正在读取轮次与统计结果…").length,
      ).toBeGreaterThan(0);
      expect(screen.queryByTestId("dashboard-chart")).not.toBeInTheDocument();
      await act(async () => {
        values.resolve(reply(metrics()));
      });
      await screen.findAllByTestId("dashboard-chart");
      expect(
        screen.queryByText("正在读取轮次与统计结果…"),
      ).not.toBeInTheDocument();
    },
  );

  it("presents empty results only after successful reads", async () => {
    backend({
      trials: () => reply({ items: [] }),
      metrics: () => reply({ state: "final", items: [] }),
    });
    page();
    expect(await screen.findByText("尚未保存轮次结果。")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(
      screen.queryByText("正在读取轮次与统计结果…"),
    ).not.toBeInTheDocument();
  });

  it.each(["run", "trials", "metrics"])(
    "does not present an initial %s failure as empty results",
    async (operation) => {
      backend({
        [operation]: () => reply({ detail: `${operation} failed` }, 500),
      });
      page();
      await screen.findByRole("alert");
      expect(screen.queryByText("尚未保存轮次结果。")).not.toBeInTheDocument();
      expect(screen.queryByTestId("dashboard-chart")).not.toBeInTheDocument();
      expect(screen.queryByText("不可用")).not.toBeInTheDocument();
    },
  );

  it("distinguishes an empty successful Run lookup from an unfinished request", async () => {
    backend({ run: () => reply({ items: [] }) });
    page();
    expect(
      await screen.findByText("未找到这份测试任务记录。"),
    ).toBeInTheDocument();
    expect(screen.queryByText("正在读取测试状态…")).not.toBeInTheDocument();
    expect(screen.queryByText("尚未保存轮次结果。")).not.toBeInTheDocument();
  });

  it("keeps previous values during a refresh, reports failure, and recovers on the next refresh", async () => {
    const responses = backend();
    page("/runs/run/results?result_view=metrics&metric_group=tokens");
    await screen.findByRole("button", { name: /32 tokens，查看数据说明/ });
    const pending = deferred();
    responses.metrics = () => pending.promise;
    fireEvent.click(screen.getByRole("button", { name: "刷新" }));
    await screen.findByText("正在刷新…", { exact: true });
    expect(
      screen.getByRole("button", { name: /32 tokens，查看数据说明/ }),
    ).toBeInTheDocument();
    await act(async () => {
      pending.resolve(reply({ detail: "refresh failed" }, 500));
    });
    await screen.findByText("更新失败，当前显示上次成功读取的结果。");
    expect(
      screen.getByRole("button", { name: /32 tokens，查看数据说明/ }),
    ).toBeInTheDocument();
    responses.metrics = () => reply(metrics(64));
    fireEvent.click(screen.getByRole("button", { name: "刷新" }));
    await screen.findByRole("button", { name: /64 tokens，查看数据说明/ });
    await waitFor(() =>
      expect(
        screen.queryByText("更新失败，当前显示上次成功读取的结果。"),
      ).not.toBeInTheDocument(),
    );
  });

  it("explicitly labels retained cached results after a 404 refresh", async () => {
    const responses = backend();
    page("/runs/run/results?result_view=metrics&metric_group=tokens");
    await screen.findByRole("button", { name: /32 tokens，查看数据说明/ });
    responses.metrics = () => reply({ detail: "result missing" }, 404);
    fireEvent.click(screen.getByRole("button", { name: "刷新" }));
    await screen.findByText("更新失败，当前显示上次成功读取的结果。");
    expect(
      screen.getByRole("button", { name: /32 tokens，查看数据说明/ }),
    ).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("未找到这份测试结果");
  });

  it("restores deep-linked views and groups across history navigation and remounts without losing scope", async () => {
    backend();
    const route =
      "/runs/run/results?panel=results&result_view=metrics&metric_group=tokens&trial=trial-1&window=last30s&from=100&to=200";
    const view = page(route);
    await screen.findByRole("button", { name: /32 tokens，查看数据说明/ });
    expect(screen.getByRole("tab", { name: "指标统计" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(screen.getByRole("combobox", { name: "指标分组" })).toHaveValue(
      "tokens",
    );
    fireEvent.change(screen.getByRole("combobox", { name: "指标分组" }), {
      target: { value: "throughput" },
    });
    fireEvent.click(screen.getByRole("tab", { name: "测试记录" }));
    fireEvent.click(screen.getByRole("button", { name: "历史后退" }));
    expect(screen.getByRole("tab", { name: "指标统计" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(screen.getByRole("combobox", { name: "指标分组" })).toHaveValue(
      "throughput",
    );
    fireEvent.click(screen.getByRole("button", { name: "历史后退" }));
    expect(screen.getByRole("combobox", { name: "指标分组" })).toHaveValue(
      "tokens",
    );
    const address = screen.getByLabelText("页面地址").textContent!;
    const query = new URLSearchParams(address.split("?")[1]);
    expect(Object.fromEntries(query)).toEqual({
      panel: "results",
      result_view: "metrics",
      metric_group: "tokens",
      trial: "trial-1",
      window: "last30s",
      from: "100",
      to: "200",
    });
    view.unmount();
    page(address);
    await screen.findByRole("button", { name: /32 tokens，查看数据说明/ });
    expect(screen.getByRole("tab", { name: "指标统计" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(screen.getByRole("combobox", { name: "指标分组" })).toHaveValue(
      "tokens",
    );
  });

  it("uses safe defaults for missing or invalid result navigation values", async () => {
    backend();
    page("/runs/run/results?result_view=unknown&metric_group=unknown");
    await screen.findByRole("heading", { name: "Results fixture" });
    expect(screen.getByRole("tab", { name: "轮次分析" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    fireEvent.click(screen.getByRole("tab", { name: "指标统计" }));
    expect(screen.getByRole("combobox", { name: "指标分组" })).toHaveValue(
      "latency",
    );
  });

  it("uses native page links and retains keyboard navigation within result sections", async () => {
    backend();
    page("/runs/run?panel=scene&trial=trial-1&window=last30s");
    await screen.findByTestId("run-scene");
    const navigation = screen.getByRole("navigation", { name: "任务页面" });
    const scene = within(navigation).getByRole("link", { name: "压测现场" });
    const results = within(navigation).getByRole("link", { name: "测试结果" });
    expect(scene).toHaveAttribute("aria-current", "page");
    expect(results).not.toHaveAttribute("aria-current");
    expect(results).toHaveAttribute(
      "href",
      "/runs/run/results?trial=trial-1&window=last30s",
    );
    results.focus();
    expect(results).toHaveFocus();
    fireEvent.click(results);
    await screen.findAllByTestId("dashboard-chart");
    expect(screen.queryByTestId("load-view")).not.toBeInTheDocument();
    const charts = screen.getByRole("tab", { name: "图表总览" });
    const analysis = screen.getByRole("tab", { name: "轮次分析" });
    charts.focus();
    fireEvent.keyDown(charts, { key: "ArrowLeft" });
    expect(analysis).toHaveFocus();
    expect(analysis).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tabpanel", { name: "轮次分析" }).id).toBe(
      analysis.getAttribute("aria-controls"),
    );
    fireEvent.keyDown(analysis, { key: "ArrowRight" });
    expect(charts).toHaveFocus();
    expect(charts).toHaveAttribute("aria-selected", "true");
    fireEvent.click(screen.getByRole("link", { name: "压测现场" }));
    await screen.findByTestId("run-scene");
    expect(screen.getByRole("link", { name: "压测现场" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("sends only supported scope fields when opening detailed result sections", async () => {
    backend();
    page(
      "/runs/run/results?panel=results&result_view=details&metric_group=tokens&trial=trial-1&window=last30s&from=100&to=200&selected_turn=turn",
    );
    await screen.findByRole("heading", { name: "Results fixture" });
    const sections = [
      ["查看测试条件与结果可信度", "evidence", {}],
      ["查看各执行阶段的状态与耗时", "stages", {}],
      ["按请求特征查看分组结果", "groups", { trial: "trial-1" }],
      [
        "查看完整统计数据（高级）",
        "statistics",
        { trial: "trial-1", window: "last30s", view: "distribution" },
      ],
    ] as const;
    for (const [label, operation, scope] of sections) {
      const details = screen.getByText(label).closest("details")!;
      details.open = true;
      fireEvent(details, new Event("toggle"));
      await waitFor(() => {
        const urls = vi
          .mocked(fetch)
          .mock.calls.map(([url]) => new URL(String(url)))
          .filter((url) => url.pathname.endsWith(`/${operation}`));
        expect(urls.length).toBeGreaterThan(0);
        for (const url of urls)
          expect(Object.fromEntries(url.searchParams)).toEqual(scope);
      });
    }
  });

  it("shows prefix cache coverage and measured counters for the selected trial", async () => {
    const prefixCache = {
      source: "vllm_prometheus",
      targets: [
        {
          name: "prefill-a",
          local: {
            reason: null,
            series: [
              {
                model_name: "model-a",
                engine: "0",
                query_tokens: 80,
                hit_tokens: 20,
                hit_rate: 0.25,
              },
            ],
          },
          external: { reason: "prefix_cache_counters_missing", series: [] },
        },
        {
          name: "prefill-b",
          local: {
            reason: null,
            series: [
              {
                model_name: "model-b",
                engine: "2",
                query_tokens: 0,
                hit_tokens: 0,
                hit_rate: null,
              },
            ],
          },
          external: {
            reason: null,
            series: [
              {
                model_name: null,
                engine: null,
                query_tokens: 12,
                hit_tokens: 6,
                hit_rate: 0.5,
              },
            ],
          },
        },
      ],
      coverage: {
        local: { observed: 2, expected: 2 },
        external: { observed: 1, expected: 2 },
      },
    };
    backend({
      evidence: () =>
        reply({
          trials: [
            { trial_id: "trial-1", prefix_cache: prefixCache },
            { trial_id: "trial-2", prefix_cache: prefixCache },
          ],
        }),
    });
    page("/runs/run/results?result_view=details&trial=trial-1");
    const details = (
      await screen.findByText("查看测试条件与结果可信度")
    ).closest("details")!;
    details.open = true;
    fireEvent(details, new Event("toggle"));

    const region = await screen.findByRole("region", {
      name: "vLLM 前缀缓存观测",
    });
    expect(region).toHaveTextContent("trial-1");
    expect(region).not.toHaveTextContent("trial-2");
    expect(region).toHaveTextContent("观测目标覆盖");
    expect(region).toHaveTextContent(/本地.*2\/2/);
    expect(region).toHaveTextContent(/KV Connector.*1\/2/);
    const table = within(region).getByRole("table");
    const cells = (row: HTMLElement) =>
      within(row)
        .getAllByRole("cell")
        .map((cell) => cell.textContent);
    expect(
      cells(within(table).getByRole("row", { name: /prefill-a.*model-a/ })),
    ).toEqual(["prefill-a", "本地", "model-a", "0", "20", "80", "25%"]);
    expect(
      cells(
        within(table).getByRole("row", { name: /prefill-b.*KV Connector/ }),
      ),
    ).toEqual(["prefill-b", "KV Connector", "—", "—", "6", "12", "50%"]);
    expect(
      within(table).getByRole("row", { name: /prefill-a.*KV Connector/ }),
    ).toHaveTextContent("/metrics 中没有 vLLM prefix cache token 计数");
    expect(
      within(table).getByRole("row", { name: /prefill-b.*model-b/ }),
    ).toHaveTextContent("查询 token 增量为 0，命中率无定义");
  });

  it("shows completed and failed cache warmups without requiring counter observations", async () => {
    const completed = {
      source: "token_prefix",
      status: "completed",
      selected_sessions: 8,
      planned_requests: 2,
      attempted_requests: 2,
      succeeded_requests: 2,
      prefix_tokens: 128,
      target_scope: "initial_cycle_0",
      backend_verification: "unverified",
    };
    backend({
      evidence: () =>
        reply({
          trials: [
            { trial_id: "trial-1", preparation: { cache_warmup: completed } },
            {
              trial_id: "trial-2",
              preparation: {
                cache_warmup: {
                  ...completed,
                  source: "first_turns",
                  status: "failed",
                  succeeded_requests: 1,
                  prefix_tokens: null,
                },
              },
            },
            {
              trial_id: "trial-3",
              preparation: {
                cache_warmup: {
                  ...completed,
                  status: "not_started",
                  selected_sessions: null,
                  planned_requests: null,
                  attempted_requests: 0,
                  succeeded_requests: 0,
                },
              },
            },
          ],
        }),
    });
    page("/runs/run/results?result_view=details");
    const details = (
      await screen.findByText("查看测试条件与结果可信度")
    ).closest("details")!;
    details.open = true;
    fireEvent(details, new Event("toggle"));

    const region = await screen.findByRole("region", { name: "缓存预热" });
    expect(region).toHaveTextContent("初始轮次（cycle 0）");
    expect(region).toHaveTextContent("后端未验证");
    expect(region).toHaveTextContent("冷启动理论命中率不适用");
    expect(region).toHaveTextContent(/精确 token 前缀.*已完成.*128/);
    expect(region).toHaveTextContent(
      /会话首轮.*失败.*成功 1 \/ 尝试 2 \/ 计划 2/,
    );
    expect(region).toHaveTextContent(/未开始.*成功 0 \/ 尝试 0 \/ 计划 未知/);
    expect(
      screen.queryByRole("region", { name: "vLLM 前缀缓存观测" }),
    ).toBeNull();
  });

  it("keeps legacy evidence readable when prefix cache diagnostics were not recorded", async () => {
    backend({
      evidence: () =>
        reply({
          trials: [{ trial_id: "trial-1", validation: "legacy-evidence" }],
        }),
    });
    page("/runs/run/results?result_view=details");
    const details = (
      await screen.findByText("查看测试条件与结果可信度")
    ).closest("details")!;
    details.open = true;
    fireEvent(details, new Event("toggle"));

    expect(await screen.findByText(/legacy-evidence/)).toBeVisible();
    expect(
      screen.queryByRole("region", { name: "vLLM 前缀缓存观测" }),
    ).toBeNull();
    expect(screen.queryByRole("region", { name: "缓存预热" })).toBeNull();
  });
});

describe("managed task lifecycle", () => {
  const task = {
    id: "run",
    run_id: "run",
    name: "长输入 2026-11-19 abc12345",
    status: "preparing",
    managed_task: true,
    results_ready: false,
  };

  it("waits for the first formal result on the same URL without requesting missing resources", async () => {
    let resultsReady = false;
    backend({
      run: () =>
        reply({
          items: [{ ...task, status: "running", results_ready: resultsReady }],
        }),
    });
    page("/runs/run", true);
    await screen.findByRole("heading", { name: "正在准备测试…" });
    expect(vi.mocked(fetch).mock.calls.map(([url]) => String(url))).toEqual([
      expect.stringContaining("/api/runs/run"),
    ]);
    fireEvent.click(screen.getByText("任务信息"));
    expect(screen.getByRole("button", { name: "删除整个任务" })).toBeDisabled();
    expect(screen.getByText(/等待任务结束后再删除/)).toBeVisible();
    resultsReady = true;
    fireEvent.click(screen.getByRole("button", { name: "刷新" }));
    expect(await screen.findByTestId("run-scene")).toBeVisible();
    expect(screen.getByLabelText("页面地址")).toHaveTextContent("/runs/run");
  });

  it("polls through the child finalizing after formal Run success", async () => {
    vi.spyOn(document, "hidden", "get").mockReturnValue(false);
    let finished = false;
    backend({
      run: () =>
        reply({
          items: [
            {
              ...RUN.items[0],
              managed_task: true,
              process_state: finished ? "exited" : "running",
              results_ready: true,
              report_available: finished,
              log_available: true,
            },
          ],
        }),
    });
    page("/runs/run/results", true);
    await screen.findByRole("heading", { name: RUN.items[0].name });
    fireEvent.click(screen.getByText("任务信息"));
    expect(screen.getByRole("button", { name: "删除整个任务" })).toBeDisabled();
    expect(screen.getByText("收尾仍在进行，结束后即可删除。")).toBeVisible();
    expect(screen.queryByRole("link", { name: "下载 HTML 报告" })).toBeNull();
    expect(screen.getByRole("link", { name: "下载诊断日志" })).toBeVisible();
    finished = true;
    await screen.findByRole(
      "link",
      { name: "下载 HTML 报告" },
      { timeout: 8000 },
    );
    expect(screen.getByRole("button", { name: "删除整个任务" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "暂停更新" })).toBeNull();
  }, 12000);

  it.each([
    ["数据加载阶段失败", "数据加载阶段失败"],
    [null, "未记录具体失败原因。"],
  ])(
    "shows the formal Run failure reason even with retained result metrics (%s)",
    async (reason, expected) => {
      backend({
        run: () =>
          reply({
            items: [
              { ...RUN.items[0], status: "failed", failure_reason: reason },
            ],
          }),
      });
      page();
      const label = await screen.findByText("失败原因", { exact: true });
      expect(label.parentElement).toHaveTextContent(expected!);
    },
  );

  it.each([false, true])(
    "shows the diagnostic log for a failed task when results_ready is %s",
    async (resultsReady) => {
      const traceback = '  File "perf_benchmark/app/main.py", line 42';
      backend({
        run: () =>
          reply({
            items: [
              {
                ...task,
                status: "failed",
                results_ready: resultsReady,
                failure_reason: "记录的异常类型为 ValueError。",
                log_available: true,
              },
            ],
          }),
        "task.log": () =>
          reply({
            tail: [
              "Traceback (most recent call last):",
              traceback,
              "[unstructured diagnostic omitted]",
              "ValueError: [message omitted]",
            ].join("\n"),
            tail_truncated: true,
          }),
      });
      page();
      expect(
        await screen.findByText(traceback.trim(), { exact: false }),
      ).toBeVisible();
      expect(screen.getByText(/ValueError: \[message omitted\]/)).toBeVisible();
      expect(screen.queryByText(/unstructured diagnostic omitted/)).toBeNull();
      const log = screen.getByRole("link", { name: "下载完整诊断日志" });
      expect(log).toHaveAttribute("href", "api/runs/run/task.log");
      expect(log).toHaveAttribute("download");
      expect(vi.mocked(fetch)).toHaveBeenCalledWith(
        expect.objectContaining({
          pathname: "/api/runs/run/task.log",
          search: "?preview=tail",
        }),
        expect.objectContaining({ cache: "no-store" }),
      );
    },
  );

  it("keeps startup failure visible and removes the identified task only after confirmation", async () => {
    let attempts = 0;
    backend({
      run: () =>
        reply({
          items: [
            {
              ...task,
              status: "failed",
              failure_reason: "启动进程提前退出",
              log_available: true,
            },
          ],
        }),
      delete: () =>
        ++attempts === 1
          ? reply({ reason: "删除失败，请重试" }, 409)
          : reply({ deleted: true }),
    });
    const { client } = page("/runs/run", true);
    await screen.findByRole("heading", { name: "任务启动失败" });
    expect(screen.getByText("启动进程提前退出")).toBeVisible();
    fireEvent.click(screen.getByText("任务信息"));
    const log = screen.getByRole("link", { name: "下载诊断日志" });
    expect(log).toHaveAttribute("href", "api/runs/run/task.log");
    expect(log).toHaveAttribute("download");
    // jsdom has the dialog element but does not implement its native methods.
    const nativeDialog = document.querySelector("dialog")!;
    nativeDialog.showModal = () => {
      nativeDialog.open = true;
    };
    nativeDialog.close = () => {
      nativeDialog.open = false;
    };
    const remove = screen.getByRole("button", { name: "删除整个任务" });
    fireEvent.click(remove);
    const confirm = screen.getByRole("dialog", { name: "永久删除任务？" });
    expect(confirm).toHaveTextContent(task.name);
    expect(confirm).toHaveTextContent("永久汇总、请求明细、日志和报告");
    fireEvent.click(screen.getByRole("button", { name: "保留任务" }));
    expect(attempts).toBe(0);
    fireEvent.click(remove);
    fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
    await screen.findByRole("alert");
    expect(screen.getByLabelText("页面地址")).toHaveTextContent("/runs/run");
    fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
    expect(
      await screen.findByRole("heading", { name: "测试列表" }),
    ).toBeVisible();
    const deletions = vi
      .mocked(fetch)
      .mock.calls.filter(([url]) =>
        String(url).endsWith("/api/control/delete"),
      );
    expect(deletions).toHaveLength(2);
    expect(deletions[1][1]).toMatchObject({
      method: "POST",
      body: JSON.stringify({ id: "run" }),
    });
    expect(client.getQueryData(["api", "/api/runs/run"])).toBeUndefined();
  });

  it.each([
    [false, true],
    [true, false],
  ])(
    "protects deletion with control=%s and managed=%s",
    async (control, managed) => {
      backend({
        run: () =>
          reply({
            items: [
              {
                ...RUN.items[0],
                managed_task: managed,
                detail_state: "expired",
                log_available: false,
                report_available: true,
              },
            ],
          }),
      });
      page("/runs/run/results", control);
      expect(await screen.findByText(/请求明细已超过七天保留期/)).toBeVisible();
      fireEvent.click(screen.getByText("任务信息"));
      expect(
        screen.queryByRole("button", { name: "删除整个任务" }),
      ).not.toBeInTheDocument();
      expect(
        screen.queryByRole("link", { name: "下载诊断日志" }),
      ).not.toBeInTheDocument();
      expect(
        screen.getByRole("link", { name: "下载 HTML 报告" }),
      ).toHaveAttribute("href", "api/runs/run/report.html");
    },
  );
});

describe("task downloads", () => {
  it("exports every trial from the existing record tab and loads public YAML only on demand", async () => {
    const preview = vi.fn(() =>
      reply({ text: "seed: 2048", truncated: false }),
    );
    backend({
      run: () =>
        reply({ items: [{ ...RUN.items[0], launch_available: true }] }),
      "launch.yaml": preview,
    });
    page("/runs/run/results?result_view=details&trial=trial-1");
    const section = await screen.findByRole("region", {
      name: "任务配置与结果导出",
    });
    expect(
      within(section).getByRole("link", { name: "下载轮次指标 CSV" }),
    ).toHaveAttribute("href", "api/runs/run/trial-metrics.csv");
    expect(
      within(section).getByRole("link", { name: "下载 HTML 报告" }),
    ).toHaveAttribute("href", "api/runs/run/report.html");
    expect(
      within(section).getByRole("link", { name: "下载启动 YAML" }),
    ).toHaveAttribute("href", "api/runs/run/launch.yaml");
    expect(preview).not.toHaveBeenCalled();
    fireEvent.click(within(section).getByText("预览本次启动参数"));
    expect(await within(section).findByText("seed: 2048")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "轮次分析" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "图表总览" })).toBeInTheDocument();
  });

  it("hides unfinished downloads and explains missing launch records", async () => {
    backend({
      run: () => reply({ items: [{ ...RUN.items[0], status: "running" }] }),
    });
    page("/runs/run/results?result_view=details");
    const section = await screen.findByRole("region", {
      name: "任务配置与结果导出",
    });
    expect(within(section).queryByRole("link")).not.toBeInTheDocument();
    expect(section).toHaveTextContent("此任务没有保存启动 YAML");
  });
});
