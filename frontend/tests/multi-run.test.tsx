import { afterEach, describe, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import Compare from "../src/pages/Compare";
import MultiRunCharts from "../src/MultiRunCharts";
import {
  multiRunChart,
  replaceRuns,
  selectedRuns,
  type ComparedRun,
} from "../src/multi-run-model";
import type { Row } from "../src/api";

vi.mock("../src/PlotlyGraph", () => ({
  default: ({ data, layout }: { data: unknown; layout: unknown }) => (
    <div
      data-testid="multi-chart"
      data-figure={JSON.stringify({ data, layout })}
    />
  ),
}));
vi.mock("../src/RunPicker", () => ({
  default: ({ onSelect }: { onSelect: (row: Row) => void }) => (
    <button onClick={() => onSelect({ id: "c", name: "模型 C" })}>
      选择模型 C
    </button>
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
    expect(chart.figures[0].traces[0]).toMatchObject({
      type: "scatter",
      mode: "markers",
      x: [2, 2],
      y: [0, 30],
    });
    expect(chart.missing[0]).toMatchObject({
      runId: "b",
      x: null,
      reason: "未记录此目标负载",
    });
    expect(
      multiRunChart(runs, "request_rate", "ttft", "p90").figures[0].traces[0],
    ).toMatchObject({ x: [5], y: [40] });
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
    expect(figure.layout.xaxis.type).toBe("linear");
    expect(figure.data[0].x).toEqual([5]);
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

function setup(url: string, rejectRun = "") {
  const calls: string[] = [];
  const posts: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input));
      calls.push(url.pathname + url.search);
      if (url.pathname === "/api/compare") {
        posts.push(JSON.parse(String(init?.body)));
        return new Response(
          JSON.stringify({
            conditions: [],
            metrics: [],
            load_qualified: [false, false],
            repetitions: [],
            quality: [],
            source_content: "未知来源",
            directly_comparable: false,
          }),
          { status: 200 },
        );
      }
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
          JSON.stringify({ items: [{ id: run.id, name: run.label }] }),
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
          items: match[2] === "trials" ? run.trials : run.metrics,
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
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { calls, posts, client };
}

describe("comparison workspace", () => {
  it("loads official names on a direct link and requires a Trial when no Run aggregate exists", async () => {
    const { calls, posts } = setup("/compare?runs=a,b");
    await screen.findByText("模型 A", { selector: ".compare-run strong" });
    expect(
      screen.getByText("模型 B", { selector: ".compare-run strong" }),
    ).toBeTruthy();
    expect(calls).toContain("/api/runs/a");
    expect(calls).toContain("/api/runs/b");
    await screen.findByText(/此测试按轮次保存结果/);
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
  it.each([
    [
      "基准结果测试任务",
      "待比较结果测试任务",
      "baseline",
      "candidate",
      "a1",
      "b1",
    ],
    [
      "待比较结果测试任务",
      "基准结果测试任务",
      "candidate",
      "baseline",
      "b1",
      "a1",
    ],
  ])(
    "keeps the other implicit role and its Trial when changing %s",
    async (
      changedLabel,
      retainedLabel,
      changedRole,
      retainedRole,
      oldTrial,
      retainedTrial,
    ) => {
      const { posts } = setup(
        "/compare?runs=a,b,c&baseline_trial=a1&candidate_trial=b1",
      );
      await screen.findByTestId("multi-chart");
      const retainedId = retainedRole === "baseline" ? "a" : "b";
      fireEvent.change(screen.getByLabelText(changedLabel), {
        target: { value: "c" },
      });
      expect(
        (screen.getByLabelText(retainedLabel) as HTMLSelectElement).value,
      ).toBe(retainedId);
      await screen.findByText(/此测试按轮次保存结果/);
      expect(
        (screen.getByRole("button", { name: "比较结果" }) as HTMLButtonElement)
          .disabled,
      ).toBe(true);
      fireEvent.change(
        screen.getByLabelText(
          changedRole === "baseline"
            ? "基准结果测试轮次"
            : "待比较结果测试轮次",
        ),
        { target: { value: "a2" } },
      );
      await waitFor(() =>
        expect(
          (
            screen.getByRole("button", {
              name: "比较结果",
            }) as HTMLButtonElement
          ).disabled,
        ).toBe(false),
      );
      fireEvent.click(screen.getByRole("button", { name: "比较结果" }));
      await waitFor(() => expect(posts).toHaveLength(1));
      expect(posts[0]).toMatchObject({
        [changedRole]: "c",
        [retainedRole]: retainedId,
        specification: { [retainedRole + "_trial"]: retainedTrial },
      });
      const specification = (
        posts[0] as { specification: Record<string, unknown> }
      ).specification;
      expect(specification[changedRole + "_trial"]).toBe("a2");
      expect(Object.values(specification)).not.toContain(oldTrial);
    },
  );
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
  it("adds an existing Run through selection and makes it a selectable formal candidate", async () => {
    const { calls } = setup("/compare?runs=a,b");
    await screen.findByTestId("multi-chart");
    fireEvent.click(screen.getByRole("button", { name: /添加测试/ }));
    fireEvent.click(screen.getByRole("button", { name: "选择模型 C" }));
    await screen.findByRole("button", { name: "移除测试 c" });
    fireEvent.change(screen.getByLabelText("待比较结果测试任务"), {
      target: { value: "c" },
    });
    expect(
      (screen.getByLabelText("待比较结果测试任务") as HTMLSelectElement).value,
    ).toBe("c");
    await waitFor(() =>
      expect(calls.filter((url) => url.includes("/c/"))).toHaveLength(3),
    );
    expect(calls.some((url) => url.includes("series"))).toBe(false);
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
  it("asks for selection before presenting comparison configuration", () => {
    setup("/compare");
    expect(screen.queryByRole("group", { name: "比较指标 1" })).toBeNull();
    expect(screen.getByText(/先选择至少两个测试/)).toBeTruthy();
  });
});
