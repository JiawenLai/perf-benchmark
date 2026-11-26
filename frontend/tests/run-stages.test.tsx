import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import {
  act,
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import RunStages from "../src/RunStages";
import { path, type Row } from "../src/api";

const names = [
  "loader",
  "normalization",
  "selector",
  "executor",
  "scheduler",
  "metrics",
  "saver",
  "exporter",
];
const clients: QueryClient[] = [];
function records(
  statuses: Record<string, string> = {},
  fallback = "not_started",
): Row[] {
  return names.map((stage) => ({
    stage,
    status: statuses[stage] ?? fallback,
    duration_s: statuses[stage] === "completed" ? 2 : null,
  }));
}
const completed = () =>
  records(Object.fromEntries(names.map((name) => [name, "completed"])));
function activeRecords() {
  return records({
    loader: "completed",
    normalization: "completed",
    selector: "completed",
    executor: "started",
    scheduler: "started",
    metrics: "started",
    saver: "started",
  });
}
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.unstubAllGlobals();
});

function setup({
  rows = activeRecords(),
  status = "running",
  trials = [],
}: {
  rows?: Row[];
  status?: string;
  trials?: Row[];
} = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  clients.push(client);
  let props = {
    id: "run-a",
    run: { status } as Row,
    trials,
    stale: false,
    paused: false,
  };
  function updateSnapshot(items: Row[], observed_at_ms?: number) {
    client.setQueryData(["api", path(props.id, "stages")], {
      items,
      observed_at_ms,
    });
  }
  updateSnapshot(rows);
  const content = () => (
    <QueryClientProvider client={client}>
      <RunStages {...props} />
    </QueryClientProvider>
  );
  const view = render(content());
  return {
    client,
    async change(next: Partial<typeof props>, nextRows?: Row[]) {
      await act(async () => {
        props = { ...props, ...next };
        if (nextRows) updateSnapshot(nextRows);
        view.rerender(content());
      });
    },
    async update(nextRows: Row[], observedAt?: number) {
      await act(async () => updateSnapshot(nextRows, observedAt));
    },
  };
}
const stages = () => screen.getByRole("region", { name: /^运行阶段$/ });
const detail = (title: string) =>
  within(stages()).getByRole("region", { name: `${title}阶段详情` });
const group = (title: string) => detail(title).closest("li")!;
const stageRow = (label: string) =>
  within(stages()).getByText(label, { exact: true }).closest("li")!;

describe("run stage timing and status", () => {
  it("shows committed and running stage times as soon as the snapshot arrives", async () => {
    const rows = activeRecords();
    rows[4].start_ms = 1000;
    const view = setup({ rows });
    await view.update(rows, 4500);
    expect(within(stages()).getAllByText("2 s")).toHaveLength(3);
    expect(
      await within(stageRow("调度负载")).findByText("已用 3.5 s"),
    ).toBeVisible();
    expect(within(stages()).queryByRole("button")).not.toBeInTheDocument();
    await view.update(rows, 9500);
    expect(
      await within(stageRow("调度负载")).findByText("已用 8.5 s"),
    ).toBeVisible();
    await view.change({ run: { status: "succeeded" } }, completed());
    expect(within(stageRow("调度负载")).getByText("2 s")).toBeVisible();
    expect(within(stages()).queryByText(/已用/)).not.toBeInTheDocument();
  });

  it("shows overlapping Metrics and Saver records while execution is current", () => {
    setup();
    expect(group("准备数据")).toHaveAttribute("data-status", "completed");
    expect(group("执行测试")).toHaveAttribute("aria-current", "step");
    expect(group("收尾结果")).not.toHaveAttribute("aria-current");
    expect(stageRow("统计指标")).toHaveAttribute("data-status", "started");
    expect(stageRow("保存结果")).toHaveAttribute("data-status", "started");
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  });

  it("prioritizes preparation despite an early Executor lifetime", () => {
    setup({
      status: "preparing",
      rows: records({
        loader: "started",
        normalization: "started",
        executor: "started",
        metrics: "started",
        saver: "started",
      }),
    });
    expect(group("准备数据")).toHaveAttribute("aria-current", "step");
    expect(group("执行测试")).not.toHaveAttribute("aria-current");
    expect(group("收尾结果")).not.toHaveAttribute("aria-current");
  });

  it("moves the current phase to finalization when execution ends", async () => {
    const view = setup();
    await view.update(
      records({
        executor: "completed",
        scheduler: "completed",
        exporter: "started",
      }),
    );
    await waitFor(() =>
      expect(group("执行测试")).toHaveAttribute("data-status", "completed"),
    );
    expect(group("收尾结果")).toHaveAttribute("aria-current", "step");
    await view.update(completed());
    await waitFor(() =>
      expect(within(stages()).queryByText("进行中")).not.toBeInTheDocument(),
    );
  });

  it("keeps measured zero and missing durations distinct", () => {
    const rows = completed();
    rows[0].duration_s = 0;
    rows[1].duration_s = null;
    setup({ status: "succeeded", rows });
    expect(within(stageRow("加载数据")).getByText("0 s")).toBeVisible();
    expect(
      within(stageRow("整理请求")).getByTitle("耗时未记录"),
    ).toHaveTextContent("—");
  });

  it("never reuses another Run's measurements or infers completion from the Run status", async () => {
    const view = setup();
    await view.change(
      { id: "run-b", run: { status: "succeeded" } },
      records({}, "not_recorded"),
    );
    expect(stageRow("加载数据")).toHaveAttribute("data-status", "not_recorded");
    expect(within(stages()).queryByText("已完成")).not.toBeInTheDocument();
    expect(within(stages()).getByText(/阶段测量尚未记录/)).toBeVisible();
  });

  it("distinguishes not-started stages and unknown returned states", () => {
    const rows = records({ loader: "unexpected_state" });
    setup({ status: "created", rows });
    expect(group("执行测试")).toHaveAttribute("data-status", "not_started");
    expect(group("准备数据")).toHaveAttribute("data-status", "unknown");
    expect(within(stageRow("加载数据")).getByText("状态未知")).toHaveAttribute(
      "title",
      "unexpected_state",
    );
  });

  it.each(["failed", "cancelled"])(
    "preserves recorded %s facts and unfinished rows",
    (status) => {
      const rows = activeRecords();
      rows[0].status = "started";
      rows[3].status = status;
      rows[3].duration_s = 0.75;
      setup({ status, rows });
      expect(stages()).toHaveAttribute("data-terminal", "true");
      expect(group("执行测试")).toHaveAttribute("data-status", status);
      expect(group("准备数据")).toHaveAttribute("data-status", "unfinished");
      expect(within(stageRow("执行请求")).getByText("0.75 s")).toBeVisible();
      expect(
        within(stageRow("加载数据")).getByText("终态未记录"),
      ).toBeVisible();
    },
  );

  it("keeps elapsed time at the last snapshot when updates are paused or fail", async () => {
    const rows = activeRecords();
    rows[4].start_ms = 1000;
    const view = setup({ rows });
    await view.update(rows, 4500);
    await view.change({ paused: true });
    expect(stages()).toHaveAttribute("data-paused", "true");
    expect(within(stages()).getByText("自动更新已暂停。")).toBeVisible();
    expect(within(stageRow("调度负载")).getByText("已用 3.5 s")).toBeVisible();
    await view.change({ paused: false });
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("read failed", { status: 500 })),
    );
    await act(async () => {
      await view.client.refetchQueries({
        queryKey: ["api", path("run-a", "stages")],
      });
    });
    expect(await within(stages()).findByText(/上次成功读取/)).toBeVisible();
    expect(stages()).toHaveAttribute("data-stale", "true");
    expect(within(stageRow("调度负载")).getByText("已用 3.5 s")).toBeVisible();
  });

  it("shows the current round and identifies its load phase as planned", () => {
    setup({
      trials: [
        {
          ordinal: 1,
          status: "running",
          load_profile: {
            target_concurrency: 10,
            load: { ramp_up_s: 10, hold_s: 20 },
          },
          load_schedule: {
            ramp_up_s: 10,
            hold_s: 20,
            stage: "hold",
            elapsed_s: 15,
            planned_concurrency: 10,
          },
        },
      ],
    });
    expect(detail("执行测试")).toHaveTextContent("当前轮次 2");
    expect(within(detail("执行测试")).getByTitle("计划位置")).toHaveTextContent(
      "目标保持",
    );
    expect(screen.queryByText(/\d+%/)).not.toBeInTheDocument();
  });
});
