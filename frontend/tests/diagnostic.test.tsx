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
vi.mock("../src/ResultDashboard", () => ({
  default: ({
    presentation,
    trials,
    selectedTrial,
    onTrial,
  }: {
    presentation?: "focus" | "support";
    trials: { trial_id: string; name: string }[];
    selectedTrial?: string;
    onTrial?: (trial: string) => void;
  }) => (
    <div
      data-testid={
        presentation === "support" ? "result-support" : "result-dashboard"
      }
    >
      {presentation === "focus" && (
        <select
          aria-label="高亮轮次"
          value={selectedTrial || ""}
          onChange={(event) => onTrial?.(event.target.value)}
        >
          <option value="">全部轮次</option>
          {trials.map((trial) => (
            <option key={trial.trial_id} value={trial.trial_id}>
              {trial.name}
            </option>
          ))}
        </select>
      )}
    </div>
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

function app(
  route: string,
  _requests = false,
  expired = false,
  runTimes = { start_ms: 100, end_ms: null as number | null },
  grafanaUrl: string | null = "https://host/grafana",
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
  fireEvent.click(await screen.findByRole("link", { name: "完整 Trace ↗" }));
  await screen.findByRole("heading", { name: "请求与 Trace" });
}

async function openMonitor(container: HTMLElement) {
  const summary = screen.queryByRole("region", { name: "推理服务监控" });
  if (summary)
    fireEvent.click(within(summary).getByRole("link", { name: "展开 ↗" }));
  else fireEvent.click(screen.getByRole("button", { name: "监控与排查" }));
  await waitFor(() => expect(container.querySelector("iframe")).not.toBeNull());
}

function openRange() {
  fireEvent.click(screen.getByText("轮次与精确时段", { exact: true }));
}

describe("desk diagnostics and detail routes", () => {
  it("opens full results with shared load sampling but no detail reads and preserves the statistics query across diagnostics", async () => {
    const view = app(
      "/runs/run?panel=results&trial=trial&window=last30s&view=means",
    );
    await screen.findByTestId("result-dashboard");
    expect(
      screen
        .getByRole("tab", { name: "测试结果" })
        .getAttribute("aria-selected"),
    ).toBe("true");
    expect(
      view.fetch.mock.calls.some(([url]) => /\/requests$/.test(url.pathname)),
    ).toBe(false);
    await waitFor(() =>
      expect(
        new Set(
          view.fetch.mock.calls
            .filter(([url]) => url.pathname.endsWith("/series"))
            .map(([url]) => url.searchParams.get("metric")),
        ),
      ).toEqual(
        new Set([
          "actual_in_flight_concurrency",
          "workload_completion",
          "offered_rps",
          "pre_output_concurrency",
          "output_concurrency",
          "completed_rps",
        ]),
      ),
    );
    expect(
      (screen.getByRole("combobox", { name: "高亮轮次" }) as HTMLSelectElement)
        .value,
    ).toBe("trial");
    expect(
      (screen.getByRole("combobox", { name: "统计范围" }) as HTMLSelectElement)
        .value,
    ).toBe("last30s");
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
      screen.getByRole("region", { name: "请求与资源诊断摘要" }),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("link", { name: "全部图表与统计 ↗" }));
    expect(screen.getByLabelText("页面地址").textContent).toContain(
      "/runs/run/results?",
    );
    fireEvent.click(screen.getByRole("tab", { name: "指标统计" }));
    await screen.findByRole("table", { name: "请求延迟 · 分布" });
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
    fireEvent.click(screen.getByRole("link", { name: "← 返回工作台" }));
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
    fireEvent.click(screen.getByRole("tab", { name: "测试结果" }));
    await screen.findByTestId("result-dashboard");
    const option = await screen.findByRole("option", { name: "最后 30 秒" });
    expect(option.getAttribute("value")).toBe("last30s");
    expect(screen.queryByTestId("plot")).toBeNull();
    expect(screen.getByTestId("load-trend")).toBeTruthy();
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
    fireEvent.click(screen.getByRole("tab", { name: "压测现场" }));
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
    fireEvent.click(screen.getByRole("tab", { name: "测试结果" }));
    await screen.findByTestId("result-dashboard");
    expect(screen.queryByTestId("plot")).toBeNull();
    expect(screen.getByTestId("load-trend")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "压测现场" }));
    await waitFor(() => expect(screen.getAllByTestId("plot")).toHaveLength(7));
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
      theme: "dark",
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
    fireEvent.click(screen.getByRole("tab", { name: "测试结果" }));
    await screen.findByTestId("result-dashboard");
    fireEvent.click(
      within(screen.getByRole("region", { name: "推理服务监控" })).getByRole(
        "link",
        { name: "展开 ↗" },
      ),
    );
    expect(
      await screen.findByText("已超出七天诊断保留期，正式汇总仍可查看。"),
    ).toBeTruthy();
    expect(view.container.querySelector("iframe")).toBeNull();
    fireEvent.click(screen.getByRole("link", { name: "← 返回工作台" }));
    expect(screen.getByTestId("result-dashboard")).toBeTruthy();
    view.unmount();
    view.client.clear();
  });

  it("starts in the scene, pauses automatic reads and resumes without losing the selected scope", async () => {
    const view = app("/runs/run?trial=trial&from=100&to=200");
    expect(
      screen
        .getByRole("tab", { name: "压测现场" })
        .getAttribute("aria-selected"),
    ).toBe("true");
    await waitFor(() =>
      expect(
        view.fetch.mock.calls.some(([url]) =>
          url.pathname.endsWith("/request-top"),
        ),
      ).toBe(true),
    );
    await waitFor(() => expect(screen.getAllByTestId("plot")).toHaveLength(7));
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
        "itl",
        "e2e",
        "workload_completion",
        "actual_in_flight_concurrency",
        "input_tokens",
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
    const view = app("/runs/run/diagnostics?from=100&to=200");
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
      "/runs/run/diagnostics?from=100&to=200&session_id=session-9",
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
      theme: "dark",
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
      await screen.findByText(
        "未配置 Grafana 地址。已保存的结果与请求证据仍可在工作台查看。",
      ),
    ).toBeTruthy();
    expect(screen.getByText(/Session 不是 Grafana 变量/)).toBeTruthy();
    expect(view.container.querySelector("iframe")).toBeNull();
    fireEvent.click(screen.getByRole("link", { name: "← 返回工作台" }));
    expect(await screen.findByRole("tab", { name: "压测现场" })).toBeTruthy();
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
      theme: "dark",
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
