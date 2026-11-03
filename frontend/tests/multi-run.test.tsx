import { afterEach, describe, expect, it, vi } from "vitest";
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
import { MemoryRouter, useLocation, useNavigate } from "react-router-dom";
import Compare from "../src/pages/Compare";
import MultiRunCharts from "../src/MultiRunCharts";
import {
  multiRunChart,
  replaceRuns,
  selectedRuns,
  type ComparedRun,
} from "../src/multi-run-model";
import type { Row, Document } from "../src/api";

vi.mock("../src/D3Chart", () => ({
  default: (props: Record<string, unknown>) => (
    <div data-testid="multi-chart" data-figure={JSON.stringify(props)} />
  ),
}));
const metric = (
  scope_id: string,
  value: number | null,
  extra: Row = {},
): Row => ({
  scope: "trial",
  scope_id,
  metric: "ttft",
  statistic: "p90",
  availability: "available",
  value,
  unit: "s",
  state: "final",
  ...extra,
});
const runs: ComparedRun[] = [
  {
    id: "a",
    label: "模型 A",
    trials: [
      {
        trial_id: "a1",
        name: "重复1",
        load_profile: { target_concurrency: 2 },
      },
      {
        trial_id: "a2",
        name: "重复2",
        load_profile: { target_concurrency: 2 },
      },
    ],
    metrics: [metric("a1", 0), metric("a2", 0.03)],
  },
  {
    id: "b",
    label: "模型 B",
    trials: [
      {
        trial_id: "b1",
        name: "并发999",
        load_profile: { target_request_rate: 5, max_concurrency: 9 },
      },
    ],
    metrics: [metric("b1", 0.04)],
  },
];

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("multi Run final statistics", () => {
  it("keeps every repetition and zero value and never infers target load from a name/cap", () => {
    const chart = multiRunChart(runs, "concurrency", "ttft", "p90");
    expect(chart.cells).toHaveLength(3);
    expect(chart.missing).toHaveLength(1);
    expect(chart.figures[0].series[0]).toMatchObject({
      kind: "scatter",
      points: [
        { x: 2, y: 0 },
        { x: 2, y: 30 },
      ],
    });
    expect(chart.missing[0]).toMatchObject({
      runId: "b",
      x: null,
      reason: "未记录此目标负载",
    });
    expect(
      multiRunChart(runs, "request_rate", "ttft", "p90").figures[0].series[0],
    ).toMatchObject({ points: [{ x: 5, y: 40 }] });
  });
  it("separates incompatible units and ignores unavailable numbers", () => {
    const all = [
      runs[0],
      {
        ...runs[1],
        trials: [
          { trial_id: "b1", load_profile: { target_concurrency: 2 } },
          { trial_id: "b2", load_profile: { target_concurrency: 3 } },
        ],
        metrics: [
          metric("b1", 7, { unit: "tokens" }),
          metric("b2", 99, {
            availability: "unavailable",
            reason: "metric_unavailable",
          }),
        ],
      },
    ];
    const chart = multiRunChart(all, "concurrency", "ttft", "p90");
    expect(chart.figures.map((figure) => figure.unit)).toEqual([
      "ms",
      "tokens",
    ]);
    expect(chart.cells.at(-1)?.value).toBeNull();
    expect(chart.missing).toHaveLength(1);
  });
  it("bounds and deduplicates URL choices and clears only replaced Trial selections", () => {
    const params = new URLSearchParams(
      "runs=a,b,c,d,e&baseline=b&candidate=a&baseline_trial=b1&candidate_trial=a1&rules=keep",
    );
    expect(selectedRuns(params)).toEqual(["a", "b", "c", "d"]);
    const next = replaceRuns(params, ["b", "c", "d"]);
    expect(next.get("baseline")).toBe("b");
    expect(next.get("baseline_trial")).toBe("b1");
    expect(next.get("candidate")).toBe("c");
    expect(next.has("candidate_trial")).toBe(false);
    expect(next.get("rules")).toBe("keep");
  });
  it("omits removed fake-zero metrics from the comparison selector", () => {
    render(
      <MemoryRouter>
        <MultiRunCharts
          runs={[
            {
              ...runs[0],
              metrics: [
                ...runs[0].metrics,
                metric("a1", 0, { metric: "rejected" }),
                metric("a1", 0, { metric: "expired" }),
                metric("a1", 0, { metric: "partial_sessions" }),
                metric("a1", 2, {
                  metric: "session_incomplete_count",
                  unit: "sessions",
                }),
              ],
            },
          ]}
        />
      </MemoryRouter>,
    );
    const options = screen.getByLabelText("对照图指标");
    expect(options.textContent).not.toMatch(
      /rejected|expired|partial_sessions/,
    );
    expect(options.textContent).toContain("未完成的会话数");
  });
  it("switches load axis without requesting time series and explains absent load", async () => {
    render(
      <MemoryRouter>
        <MultiRunCharts runs={runs} />
      </MemoryRouter>,
    );
    expect(screen.getByText(/1 个轮次缺少目标负载/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("对照图目标负载"), {
      target: { value: "request_rate" },
    });
    await waitFor(() =>
      expect(screen.getByText(/2 个轮次缺少目标负载/)).toBeTruthy(),
    );
    const figure = JSON.parse(
      screen.getByTestId("multi-chart").getAttribute("data-figure")!,
    );
    expect(figure.xType ?? "number").toBe("number");
    expect(figure.series[0].points.map((p: { x: number }) => p.x)).toEqual([5]);
  });
  it("keeps implicit pair Trial selections when adding or reordering the roster", () => {
    const params = new URLSearchParams(
      "runs=a,b&baseline_trial=a1&candidate_trial=b1",
    );
    const next = replaceRuns(params, ["c", "a", "b"]);
    expect(next.get("baseline")).toBe("a");
    expect(next.get("candidate")).toBe("b");
    expect(next.get("baseline_trial")).toBe("a1");
    expect(next.get("candidate_trial")).toBe("b1");
    const removed = replaceRuns(params, ["b", "c"]);
    expect(removed.get("baseline")).toBe("b");
    expect(removed.get("candidate")).toBe("c");
    expect(removed.has("baseline_trial")).toBe(false);
    expect(removed.has("candidate_trial")).toBe(false);
  });
});

function ComparisonHistory() {
  const location = useLocation();
  const navigate = useNavigate();
  return (
    <>
      <output aria-label="当前比较地址">{location.search}</output>
      <button onClick={() => navigate("/compare?baseline=a&candidate=c")}>
        跳到另一对任务
      </button>
      <button onClick={() => navigate(-1)}>返回上一对任务</button>
    </>
  );
}

function setup(
  url: string,
  rejectRun = "",
  options: {
    catalog?: (query: URLSearchParams) => Document;
    status?: string;
    trials?: Record<string, Row[]>;
    metrics?: Record<string, Row[]>;
    comparison?: Row;
    beforeResponse?: (url: URL) => Promise<void>;
  } = {},
) {
  const calls: string[] = [];
  const posts: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input));
      calls.push(url.pathname + url.search);
      if (options.beforeResponse) await options.beforeResponse(url);
      if (url.pathname === "/api/compare") {
        posts.push(JSON.parse(String(init?.body)));
        return new Response(
          JSON.stringify(
            options.comparison ?? {
              conditions: [],
              metrics: [],
              load_qualified: [false, false],
              repetitions: [],
              quality: [],
              source_content: "未知来源",
              directly_comparable: false,
            },
          ),
          { status: 200 },
        );
      }
      if (url.pathname === "/api/runs")
        return new Response(
          JSON.stringify(
            options.catalog?.(url.searchParams) ?? {
              items: [...runs, { id: "c", label: "模型 C" }].map((run) => ({
                id: run.id,
                name: run.label,
                status: "succeeded",
              })),
              total: 3,
            },
          ),
        );
      const match = url.pathname.match(
        /\/runs\/(\w+)(?:\/(trials|metrics|comparison-options))?$/,
      );
      if (!match) throw new Error("unexpected URL " + url);
      if (match[1] === rejectRun)
        return new Response(JSON.stringify({ reason: "missing" }), {
          status: 404,
        });
      const run = runs.find((r) => r.id === match[1]) || {
        ...runs[0],
        id: "c",
        label: "模型 C",
      };
      if (!match[2])
        return new Response(
          JSON.stringify({
            items: [
              {
                id: run.id,
                name: run.label,
                status: options.status ?? "succeeded",
              },
            ],
          }),
        );
      if (match[2] === "comparison-options")
        return new Response(
          JSON.stringify({
            items: run.metrics,
            windows: [{ window: "overall" }, { window: "hold" }],
            conditions: [{ name: "model", status: "observed" }],
          }),
        );
      return new Response(
        JSON.stringify({
          items:
            match[2] === "trials"
              ? (options.trials?.[run.id] ?? run.trials)
              : (options.metrics?.[run.id] ?? run.metrics),
          state: "final",
        }),
        { status: 200 },
      );
    }),
  );
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false, staleTime: Infinity },
      mutations: { retry: false },
    },
  });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[url]}>
        <Compare />
        <ComparisonHistory />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { calls, posts, client };
}

describe("comparison workspace", () => {
  it.each([
    {
      returnTo: "/runs?search=model%20A&status=failed&page=2",
      expected: "/runs?search=model%20A&status=failed&page=2",
    },
    { returnTo: "https://external.invalid/runs", expected: "/runs" },
    { returnTo: "//external.invalid/runs", expected: "/runs" },
    { returnTo: "/runs?status=failed#section", expected: "/runs" },
  ])(
    "keeps both result Trial scopes and a safe list return target from $returnTo",
    async ({ returnTo, expected }) => {
      setup(
        `/compare?baseline=a&candidate=b&baseline_trial=a1&candidate_trial=b1&return_to=${encodeURIComponent(returnTo)}`,
      );
      const compare = screen.getByRole("button", { name: "比较结果" });
      await waitFor(() => expect(compare).toBeEnabled());
      fireEvent.click(compare);
      const conclusion = await screen.findByRole("region", {
        name: "比较结论",
      });
      for (const [name, pathname, trial] of [
        ["查看基准结果", "/runs/a", "a1"],
        ["查看候选结果", "/runs/b", "b1"],
      ]) {
        const link = within(conclusion).getByRole("link", { name });
        const destination = new URL(
          link.getAttribute("href")!,
          "https://workbench.invalid",
        );
        expect(destination.pathname).toBe(pathname);
        expect(destination.searchParams.get("trial")).toBe(trial);
        expect(destination.searchParams.get("return_to")).toBe(expected);
      }
    },
  );
  it("defaults both sole required Trials in the URL and only posts on explicit comparison", async () => {
    const { posts } = setup("/compare?baseline=a&candidate=b", "", {
      trials: { a: [runs[0].trials[0]] },
    });
    await waitFor(() =>
      expect(screen.getByLabelText("当前比较地址")).toHaveTextContent(
        "baseline_trial=a1",
      ),
    );
    expect(screen.getByLabelText("当前比较地址")).toHaveTextContent(
      "candidate_trial=b1",
    );
    expect(screen.getByLabelText("基准结果测试轮次")).toHaveValue("a1");
    expect(screen.getByLabelText("待比较结果测试轮次")).toHaveValue("b1");
    const button = screen.getByRole("button", { name: "比较结果" });
    await waitFor(() => expect(button).toBeEnabled());
    expect(button).toBeVisible();
    expect(posts).toEqual([]);
    fireEvent.click(button);
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({
      specification: { baseline_trial: "a1", candidate_trial: "b1" },
    });
  });
  it("keeps multiple Trials unselected while defaulting the other sole Trial", async () => {
    const { posts } = setup("/compare?baseline=a&candidate=b");
    await waitFor(() =>
      expect(screen.getByLabelText("待比较结果测试轮次")).toHaveValue("b1"),
    );
    expect(screen.getByLabelText("基准结果测试轮次")).toHaveValue("");
    expect(screen.getByLabelText("当前比较地址").textContent).not.toContain(
      "baseline_trial",
    );
    expect(screen.getByRole("button", { name: "比较结果" })).toBeDisabled();
    expect(posts).toEqual([]);
  });
  it("preserves an explicit valid Trial when the other side receives its sole default", async () => {
    const { posts } = setup(
      "/compare?baseline=a&candidate=b&baseline_trial=a2",
    );
    await waitFor(() =>
      expect(screen.getByLabelText("待比较结果测试轮次")).toHaveValue("b1"),
    );
    expect(screen.getByLabelText("基准结果测试轮次")).toHaveValue("a2");
    expect(screen.getByLabelText("当前比较地址")).toHaveTextContent(
      "baseline_trial=a2",
    );
    expect(posts).toEqual([]);
  });
  it("keeps Run scope when aggregate metrics exist even with sole Trials", async () => {
    setup("/compare?baseline=a&candidate=b", "", {
      trials: { a: [runs[0].trials[0]] },
      metrics: {
        a: [metric("a", 1, { scope: "run" })],
        b: [metric("b", 2, { scope: "run" })],
      },
    });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "比较结果" })).toBeEnabled(),
    );
    expect(screen.getByLabelText("基准结果测试轮次")).toHaveValue("");
    expect(screen.getByLabelText("待比较结果测试轮次")).toHaveValue("");
    expect(screen.getByLabelText("当前比较地址").textContent).not.toContain(
      "_trial",
    );
  });
  it("preserves and explicitly blocks an invalid URL Trial instead of replacing it", async () => {
    const { posts } = setup(
      "/compare?baseline=a&candidate=b&baseline_trial=deleted",
      "",
      {
        trials: { a: [runs[0].trials[0]] },
      },
    );
    await screen.findByRole("alert", { name: "轮次选择无效" });
    expect(screen.getByLabelText("当前比较地址")).toHaveTextContent(
      "baseline_trial=deleted",
    );
    expect(screen.getByLabelText("基准结果测试轮次")).toHaveValue("deleted");
    expect(screen.getByRole("button", { name: "比较结果" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("基准结果测试轮次"), {
      target: { value: "a1" },
    });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "比较结果" })).toBeEnabled(),
    );
    expect(posts).toEqual([]);
  });
  it("never writes a late sole Trial into another pair and restores defaults on history return", async () => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const { posts } = setup("/compare?baseline=a&candidate=b", "", {
      trials: {
        a: [runs[0].trials[0]],
        c: [{ trial_id: "c1", name: "C 唯一轮次" }],
      },
      beforeResponse: (url) =>
        url.pathname === "/api/runs/b/trials" ? gate : Promise.resolve(),
    });
    await screen.findByText("模型 B", { selector: ".compare-run strong" });
    fireEvent.click(screen.getByRole("button", { name: "跳到另一对任务" }));
    await waitFor(() =>
      expect(screen.getByLabelText("待比较结果测试轮次")).toHaveValue("c1"),
    );
    await act(async () => {
      release();
      await gate;
    });
    expect(screen.getByLabelText("当前比较地址")).toHaveTextContent(
      "candidate=c",
    );
    expect(screen.getByLabelText("当前比较地址")).not.toHaveTextContent(
      "candidate_trial=b1",
    );
    fireEvent.click(screen.getByRole("button", { name: "返回上一对任务" }));
    await waitFor(() =>
      expect(screen.getByLabelText("待比较结果测试轮次")).toHaveValue("b1"),
    );
    expect(screen.getByLabelText("当前比较地址")).toHaveTextContent(
      "candidate=b",
    );
    expect(posts).toEqual([]);
  });
  it("shows concrete server blockers before folded evidence and preserves numeric precision", async () => {
    const { posts } = setup(
      "/compare?baseline=a&candidate=b&baseline_trial=a1&candidate_trial=b1",
      "",
      {
        comparison: {
          conditions: [
            {
              condition: "model",
              verified: true,
              changed: true,
              allowed_change: false,
            },
            {
              condition: "source_identity",
              verified: false,
              changed: false,
              allowed_change: false,
            },
          ],
          metrics: [
            {
              metric: "ttft",
              statistic: "p99",
              window: "overall",
              unit: "s",
              baseline: 0.12212499992708331,
              candidate: 0,
              delta: -0.12212499992708331,
              relative_delta: -1,
              decision: "indeterminate",
              reason: null,
              max_regression_ratio: 0.05,
            },
            {
              metric: "e2e",
              statistic: "p99",
              window: "overall",
              unit: "s",
              baseline: null,
              candidate: 0,
              delta: null,
              relative_delta: null,
              decision: "indeterminate",
              reason: "metric_unavailable",
              max_regression_ratio: null,
            },
          ],
          load_qualified: [true, false],
          repetitions: [
            { selected: 1, valid: 1, invalid: 0 },
            { selected: 1, valid: 0, invalid: 1 },
          ],
          quality: [],
          source_content: "原始数据内容一致性未验证",
          directly_comparable: false,
        },
      },
    );
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "比较结果" })).toBeEnabled(),
    );
    fireEvent.click(screen.getByRole("button", { name: "比较结果" }));
    const conclusion = await screen.findByRole("region", { name: "比较结论" });
    expect(conclusion).toHaveTextContent("模型：已变化，未允许此变化");
    expect(conclusion).toHaveTextContent("数据来源：未核实");
    expect(conclusion).toHaveTextContent("候选负载检查未通过");
    expect(
      within(conclusion).getByRole("link", { name: "查看候选结果" }),
    ).toHaveAttribute("href", "/runs/b?trial=b1&return_to=%2Fruns");
    const evidence = screen
      .getByText("测试条件与完整比较依据")
      .closest("details")!;
    expect(evidence).not.toHaveAttribute("open");
    const table = screen.getByRole("table", { name: "时延对比" });
    expect(table).toHaveTextContent("122.12");
    expect(table).toHaveTextContent("ms");
    expect(table).toHaveTextContent("未记录");
    expect(table).toHaveTextContent("未知");
    expect(within(table).getByTitle("0.12212499992708331 s")).toHaveTextContent(
      "122.12",
    );
    expect(within(table).getAllByTitle("0 s")[0]).toHaveTextContent("0");
    fireEvent.click(screen.getByText("测试条件与完整比较依据"));
    expect(evidence).toHaveAttribute("open");
    fireEvent.click(screen.getByText("查看比较依据与原始判定"));
    expect(screen.getByText(/"baseline": 0.12212499992708331/)).toBeVisible();
    expect(posts).toHaveLength(1);
  });

  for (const delayedEndpoint of ["trials", "metrics"]) {
    it(`waits for delayed ${delayedEndpoint} before handing focus to usable trial choices`, async () => {
      let release!: () => void;
      const gate = new Promise<void>((resolve) => {
        release = resolve;
      });
      setup("/compare", "", {
        beforeResponse: (url) =>
          url.pathname.endsWith("/" + delayedEndpoint)
            ? gate
            : Promise.resolve(),
      });
      fireEvent.click(
        await screen.findByRole("button", { name: "选用 模型 A (a)" }),
      );
      fireEvent.click(
        await screen.findByRole("button", { name: "选用 模型 B (b)" }),
      );
      await screen.findByText("模型 B", { selector: ".compare-run strong" });
      const baselineTrial = screen.getByLabelText("基准结果测试轮次");
      const focusedWhileLoading = document.activeElement === baselineTrial;
      await act(async () => {
        release();
        await gate;
      });
      expect(focusedWhileLoading).toBe(false);
      await waitFor(() => expect(baselineTrial).toHaveFocus());
      expect(baselineTrial).toBeRequired();
      expect(within(baselineTrial).getAllByRole("option")).toHaveLength(3);
    });
  }

  it("does not move focus after the user continues elsewhere while trial choices load", async () => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    setup("/compare", "", {
      beforeResponse: (url) =>
        url.pathname.endsWith("/trials") ? gate : Promise.resolve(),
    });
    fireEvent.click(
      await screen.findByRole("button", { name: "选用 模型 A (a)" }),
    );
    fireEvent.click(
      await screen.findByRole("button", { name: "选用 模型 B (b)" }),
    );
    await screen.findByText("模型 B", { selector: ".compare-run strong" });
    const chosen = screen.getByRole("button", { name: "更换候选任务" });
    act(() => chosen.focus());
    await act(async () => {
      release();
      await gate;
    });
    await waitFor(() =>
      expect(
        within(screen.getByLabelText("基准结果测试轮次")).getAllByRole(
          "option",
        ),
      ).toHaveLength(3),
    );
    expect(chosen).toHaveFocus();
  });
  it("keeps advanced rules folded after trials are ready and preserves manual access", async () => {
    const { posts } = setup("/compare?baseline=a&candidate=b");
    await screen.findByText("模型 A", { selector: ".compare-run strong" });
    const summary = await screen.findByText("高级比较规则");
    const disclosure = summary.closest("details")!;
    await waitFor(() => expect(disclosure).not.toHaveAttribute("open"));
    expect(screen.getByRole("group", { name: "比较指标 1" })).not.toBeVisible();
    expect(
      screen.getByRole("status", { name: "比较准备状态" }),
    ).toHaveTextContent("选择基准轮次");
    fireEvent.click(summary);
    expect(disclosure).toHaveAttribute("open");
    expect(screen.getByRole("button", { name: "比较结果" })).toBeDisabled();
    fireEvent.click(summary);
    expect(disclosure).not.toHaveAttribute("open");
    fireEvent.change(screen.getByLabelText("基准结果测试轮次"), {
      target: { value: "a1" },
    });
    expect(disclosure).not.toHaveAttribute("open");
    fireEvent.change(screen.getByLabelText("待比较结果测试轮次"), {
      target: { value: "b1" },
    });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "比较结果" })).toBeEnabled(),
    );
    expect(disclosure).not.toHaveAttribute("open");
    expect(screen.getByRole("button", { name: "比较结果" })).toBeVisible();
    fireEvent.click(summary);
    expect(screen.getByRole("group", { name: "比较指标 1" })).toBeVisible();
    expect(posts).toEqual([]);
  });
  it("hands focus from task selection to the candidate, trials, and back to its opener", async () => {
    setup("/compare?return_to=%2Fruns%3Fstatus%3Dfailed%26page%3D2");
    expect(screen.getByRole("link", { name: "返回任务列表" })).toHaveAttribute(
      "href",
      "/runs?status=failed&page=2",
    );
    expect(
      screen.getByRole("status", { name: "比较准备状态" }),
    ).toHaveTextContent("选择基准任务");
    const search = screen.getByRole("searchbox", { name: "查找任务" });
    expect(search).toHaveFocus();
    fireEvent.click(
      await screen.findByRole("button", { name: "选用 模型 A (a)" }),
    );
    await waitFor(() =>
      expect(screen.getByRole("searchbox", { name: "查找任务" })).toHaveFocus(),
    );
    expect(
      screen.getByRole("region", { name: "选择候选任务" }),
    ).toContainElement(document.activeElement as HTMLElement);
    fireEvent.click(
      await screen.findByRole("button", { name: "选用 模型 B (b)" }),
    );
    await waitFor(() =>
      expect(screen.getByLabelText("基准结果测试轮次")).toHaveFocus(),
    );
    expect(
      screen.getByRole("status", { name: "比较准备状态" }),
    ).toHaveTextContent("选择基准轮次");
    fireEvent.click(screen.getByRole("button", { name: "更换候选任务" }));
    fireEvent.keyDown(screen.getByRole("region", { name: "选择候选任务" }), {
      key: "Escape",
    });
    expect(
      screen.queryByRole("region", { name: "选择候选任务" }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "更换候选任务" })).toHaveFocus();
  });

  it("focuses the comparison conclusion and clears it after rule inputs change", async () => {
    const { posts } = setup(
      "/compare?baseline=a&candidate=b&baseline_trial=a1&candidate_trial=b1",
    );
    const compare = screen.getByRole("button", { name: "比较结果" });
    await waitFor(() => expect(compare).toBeEnabled());
    expect(
      screen.getByRole("status", { name: "比较准备状态" }),
    ).toHaveTextContent("可以比较");
    fireEvent.click(compare);
    const conclusion = await screen.findByRole("region", { name: "比较结论" });
    await waitFor(() => expect(conclusion).toHaveFocus());
    expect(posts).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "添加比较指标" }));
    expect(
      screen.queryByRole("region", { name: "比较结论" }),
    ).not.toBeInTheDocument();
    expect(posts).toHaveLength(1);
  });

  it("loads official names on a direct link and requires a Trial when no Run aggregate exists", async () => {
    const { calls, posts } = setup("/compare?runs=a,b");
    await screen.findByText("模型 A", { selector: ".compare-run strong" });
    expect(
      screen.getByText("模型 B", { selector: ".compare-run strong" }),
    ).toBeTruthy();
    expect(calls).toContain("/api/runs/a");
    expect(calls).toContain("/api/runs/b");
    await waitFor(() =>
      expect(
        screen.getByRole("status", { name: "比较准备状态" }),
      ).toHaveTextContent("选择基准轮次"),
    );
    const compareForm = (
      screen.getByRole("button", { name: "比较结果" }) as HTMLButtonElement
    ).form;
    for (const label of ["基准结果测试轮次", "待比较结果测试轮次"]) {
      const select = screen.getByLabelText(label) as HTMLSelectElement;
      expect(select.form).toBe(compareForm);
      expect(select.closest("article")).not.toBeNull();
    }
    expect(
      (screen.getByLabelText("基准结果测试轮次") as HTMLSelectElement)
        .selectedOptions[0].text,
    ).toBe("请选择要比较的轮次");
    expect(
      (screen.getByRole("button", { name: "比较结果" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
    expect(posts).toEqual([]);
  });
  it("rejects a malformed URL threshold instead of submitting it as an unset limit", async () => {
    const rules = encodeURIComponent(
      JSON.stringify([
        {
          metric: "e2e",
          statistic: "p99",
          window: "overall",
          direction: "lower",
          threshold: "not-a-number",
        },
      ]),
    );
    const { posts } = setup("/compare?runs=a,b&rules=" + rules);
    await screen.findByText(/比较设置无法读取/);
    fireEvent.click(screen.getByRole("button", { name: "比较结果" }));
    expect(posts).toHaveLength(0);
  });
  it("keeps exactly the selected baseline and candidate and ignores additional URL roster entries", async () => {
    const { calls } = setup(
      "/compare?runs=a,b,c&baseline=b&candidate=a&baseline_trial=b1&candidate_trial=a1",
    );
    await screen.findByText("模型 A", { selector: ".compare-run strong" });
    expect(screen.getAllByRole("article")).toHaveLength(2);
    expect(screen.queryByLabelText("基准结果测试任务")).toBeNull();
    expect(screen.queryByRole("button", { name: /添加测试/ })).toBeNull();
    expect(calls.some((url) => url.includes("/runs/c"))).toBe(false);
    expect(
      screen.getByRole("link", { name: "返回任务列表" }).getAttribute("href"),
    ).toBe("/runs");
  });
  it("loads final results and bounded option catalogs without time series and submits one explicit pair", async () => {
    const { calls, posts } = setup(
      "/compare?runs=a,b&baseline_trial=a1&candidate_trial=b1",
    );
    await screen.findByTestId("multi-chart");
    await waitFor(() =>
      expect(
        (screen.getByRole("button", { name: "比较结果" }) as HTMLButtonElement)
          .disabled,
      ).toBe(false),
    );
    expect(calls.sort()).toEqual(
      [
        "/api/runs/a",
        "/api/runs/b",
        "/api/runs/a/metrics?window=overall",
        "/api/runs/a/trials",
        "/api/runs/b/metrics?window=overall",
        "/api/runs/b/trials",
        "/api/runs/a/comparison-options?window=overall&trial=a1",
        "/api/runs/b/comparison-options?window=overall&trial=b1",
      ].sort(),
    );
    fireEvent.click(screen.getByRole("button", { name: "比较结果" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({
      baseline: "a",
      candidate: "b",
      specification: { baseline_trial: "a1", candidate_trial: "b1" },
    });
    expect(
      await screen.findByText(/测试条件尚未满足直接比较要求/),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "交换基准与候选" }));
    expect(screen.queryByText(/测试条件尚未满足直接比较要求/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "比较结果" }));
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[1]).toMatchObject({
      baseline: "b",
      candidate: "a",
      specification: { baseline_trial: "b1", candidate_trial: "a1" },
    });
  });
  it("does not show partial or cached charts when a selected Run fails", async () => {
    setup("/compare?runs=a,b", "b");
    await screen.findByRole("button", { name: "重新加载对照数据" });
    expect(screen.queryByTestId("multi-chart")).toBeNull();
    expect(
      (screen.getByRole("button", { name: "比较结果" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
  });
  it("selects recorded metric, statistic and window identifiers and keeps explicit allowed changes", async () => {
    const { calls, posts } = setup(
      "/compare?runs=a,b&baseline_trial=a1&candidate_trial=b1",
    );
    await waitFor(() =>
      expect(
        (screen.getByRole("button", { name: "比较结果" }) as HTMLButtonElement)
          .disabled,
      ).toBe(false),
    );
    const rule = screen.getByRole("group", { name: "比较指标 1" });
    fireEvent.change(within(rule).getByRole("combobox", { name: "指标" }), {
      target: { value: "ttft" },
    });
    expect(
      (
        within(rule).getByRole("combobox", {
          name: "统计值",
        }) as HTMLSelectElement
      ).value,
    ).toBe("p90");
    fireEvent.change(within(rule).getByRole("combobox", { name: "统计时段" }), {
      target: { value: "hold" },
    });
    fireEvent.click(screen.getByText(/允许变化的测试条件/));
    fireEvent.click(await screen.findByRole("checkbox", { name: "模型" }));
    await waitFor(() =>
      expect(
        (screen.getByRole("button", { name: "比较结果" }) as HTMLButtonElement)
          .disabled,
      ).toBe(false),
    );
    fireEvent.click(screen.getByRole("button", { name: "比较结果" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({
      specification: {
        allowed_changes: ["model"],
        metrics: [{ metric: "ttft", statistic: "p90", window: "hold" }],
      },
    });
    expect(
      calls.filter((url) => url.includes("comparison-options?window=hold")),
    ).toHaveLength(2);
    expect(
      await screen.findByText(/测试条件尚未满足直接比较要求/),
    ).toBeTruthy();
  });
  it("selects both tasks within the independent comparison page", async () => {
    const { calls } = setup("/compare");
    expect(screen.queryByRole("group", { name: "比较指标 1" })).toBeNull();
    fireEvent.click(
      await screen.findByRole("button", { name: "选用 模型 A (a)" }),
    );
    await screen.findByRole("region", { name: "选择候选任务" });
    expect(
      (
        (await screen.findByRole("button", {
          name: "选用 模型 A (a)",
        })) as HTMLButtonElement
      ).disabled,
    ).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "选用 模型 B (b)" }));
    await screen.findByRole("group", { name: "比较指标 1" });
    expect(screen.queryByRole("region", { name: "选择候选任务" })).toBeNull();
    expect(calls).toContain("/api/runs?group=history&page=1&page_size=50");
  });
  it("keeps a preselected baseline Trial and clears only the changed candidate Trial", async () => {
    const { posts } = setup("/compare?baseline=a&baseline_trial=a1");
    fireEvent.click(
      await screen.findByRole("button", { name: "选用 模型 B (b)" }),
    );
    await screen.findByRole("group", { name: "比较指标 1" });
    fireEvent.change(screen.getByLabelText("待比较结果测试轮次"), {
      target: { value: "b1" },
    });
    await waitFor(() =>
      expect(
        (screen.getByRole("button", { name: "比较结果" }) as HTMLButtonElement)
          .disabled,
      ).toBe(false),
    );
    fireEvent.click(screen.getByRole("button", { name: "更换候选任务" }));
    fireEvent.click(
      await screen.findByRole("button", { name: "选用 模型 C (c)" }),
    );
    await waitFor(() =>
      expect(
        screen.getByRole("status", { name: "比较准备状态" }),
      ).toHaveTextContent("选择候选轮次"),
    );
    expect(
      (screen.getByLabelText("基准结果测试轮次") as HTMLSelectElement).value,
    ).toBe("a1");
    expect(
      (screen.getByLabelText("待比较结果测试轮次") as HTMLSelectElement).value,
    ).toBe("");
    fireEvent.change(screen.getByLabelText("待比较结果测试轮次"), {
      target: { value: "a2" },
    });
    await waitFor(() =>
      expect(
        (screen.getByRole("button", { name: "比较结果" }) as HTMLButtonElement)
          .disabled,
      ).toBe(false),
    );
    fireEvent.click(screen.getByRole("button", { name: "比较结果" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({
      baseline: "a",
      candidate: "c",
      specification: { baseline_trial: "a1", candidate_trial: "a2" },
    });
  });
  it("queries another catalog page and submits search against the complete task catalog", async () => {
    const { calls } = setup("/compare", "", {
      catalog: (query) => ({
        items:
          query.get("page") === "2" || query.get("search") === "模型 C"
            ? [{ id: "c", name: "模型 C", status: "cancelled" }]
            : [{ id: "a", name: "模型 A", status: "failed" }],
        total: query.has("search") ? 1 : 51,
      }),
    });
    await screen.findByRole("button", { name: "选用 模型 A (a)" });
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    await screen.findByRole("button", { name: "选用 模型 C (c)" });
    expect(calls).toContain("/api/runs?group=history&page=2&page_size=50");
    fireEvent.change(screen.getByRole("searchbox", { name: "查找任务" }), {
      target: { value: "模型 C" },
    });
    fireEvent.click(screen.getByRole("button", { name: "搜索任务" }));
    await waitFor(() =>
      expect(
        calls.some((value) => value.includes("page=1&page_size=50&search=")),
      ).toBe(true),
    );
    fireEvent.click(
      await screen.findByRole("button", { name: "选用 模型 C (c)" }),
    );
    await screen.findByText("模型 C", { selector: ".compare-run strong" });
  });
  it("disables active and duplicate tasks and blocks active identities supplied directly", async () => {
    const view = setup(
      "/compare?baseline=a&candidate=b&baseline_trial=a1&candidate_trial=b1",
      "",
      {
        status: "running",
        catalog: () => ({
          items: [
            { id: "active", name: "运行中", status: "running" },
            { id: "dup", name: "冲突", status: "failed" },
          ],
          duplicate_run_ids: ["dup"],
          total: 2,
        }),
      },
    );
    await screen.findByText(/仅可比较已结束且身份明确/);
    expect(
      (screen.getByRole("button", { name: "比较结果" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "更换候选任务" }));
    for (const name of ["选用 运行中 (active)", "选用 冲突 (dup)"])
      expect(
        ((await screen.findByRole("button", { name })) as HTMLButtonElement)
          .disabled,
      ).toBe(true);
    expect(view.posts).toEqual([]);
  });
});
