import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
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
    plugin: "standard",
    status: statuses[stage] ?? fallback,
    duration_s: statuses[stage] === "completed" ? 2 : null,
  }));
}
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
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function setup({
  rows = activeRecords(),
  status = "running",
  trials = [],
  compact = false,
}: { rows?: Row[]; status?: string; trials?: Row[]; compact?: boolean } = {}) {
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false, staleTime: Infinity, gcTime: Infinity },
    },
  });
  clients.push(client);
  let props = {
    id: "run-a",
    run: { status } as Row,
    trials,
    stale: false,
    paused: false,
    compact,
  };
  client.setQueryData(["api", path(props.id, "stages")], { items: rows });
  const content = () => (
    <QueryClientProvider client={client}>
      <RunStages {...props} />
    </QueryClientProvider>
  );
  const view = render(content());
  return {
    ...view,
    client,
    async change(next: Partial<typeof props>, nextRows?: Row[]) {
      await act(async () => {
        props = { ...props, ...next };
        if (nextRows)
          client.setQueryData(["api", path(props.id, "stages")], {
            items: nextRows,
          });
        view.rerender(content());
      });
    },
    async update(nextRows: Row[]) {
      await act(async () => {
        client.setQueryData(["api", path(props.id, "stages")], {
          items: nextRows,
        });
      });
    },
  };
}
const trigger = (title: string) => screen.getByRole("button", { name: title });
const group = (title: string) => trigger(title).closest("li")!;

describe("run stage narrative", () => {
  it("keeps failed facts visible in compact results and lets the user open their details", () => {
    const rows = activeRecords();
    rows[3].status = "failed";
    setup({ status: "failed", rows, compact: true });
    expect(group("执行测试")).toHaveAttribute("data-status", "failed");
    expect(trigger("执行测试")).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(trigger("执行测试"));
    expect(
      screen.getByRole("region", { name: "执行测试阶段详情" }),
    ).toHaveTextContent("失败");
  });
  it("keeps active stages collapsed and exposes Metrics/Saver lifetimes on demand", () => {
    setup();
    expect(group("准备数据")).toHaveAttribute("data-status", "completed");
    expect(group("执行测试")).toHaveAttribute("data-current", "true");
    expect(group("收尾结果")).toHaveAttribute("data-current", "false");
    expect(trigger("执行测试")).toHaveAttribute("aria-expanded", "false");
    expect(trigger("收尾结果")).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(trigger("收尾结果"));
    const finish = screen.getByRole("region", { name: "收尾结果阶段详情" });
    expect(within(finish).getAllByText("生命周期已开始")).toHaveLength(2);
    expect(screen.getByText(/生命周期记录可重叠/)).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  });

  it("prioritizes actual preparation despite an early Executor lifetime", () => {
    setup({
      status: "preparing",
      rows: records({
        loader: "started",
        normalization: "started",
        selector: "started",
        executor: "started",
        metrics: "started",
        saver: "started",
      }),
    });
    expect(group("准备数据")).toHaveAttribute("data-current", "true");
    expect(group("执行测试")).toHaveAttribute("data-current", "false");
    expect(group("收尾结果")).toHaveAttribute("data-current", "false");
    expect(trigger("准备数据")).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(trigger("准备数据"));
    expect(
      screen.getByRole("region", { name: "准备数据阶段详情" }),
    ).toBeInTheDocument();
  });

  it("identifies finalization from execution terminal facts and actual Exporter start", () => {
    setup({
      rows: records({
        loader: "completed",
        normalization: "completed",
        selector: "completed",
        executor: "completed",
        scheduler: "completed",
        metrics: "started",
        saver: "started",
        exporter: "started",
      }),
    });
    expect(group("执行测试")).toHaveAttribute("data-status", "completed");
    expect(trigger("执行测试")).toHaveAttribute("aria-expanded", "false");
    expect(group("收尾结果")).toHaveAttribute("data-current", "true");
    expect(trigger("收尾结果")).toHaveAttribute("aria-expanded", "false");
  });

  it("collapses completed groups and displays only recorded terminal duration, including zero", () => {
    const rows = records(
      Object.fromEntries(names.map((name) => [name, "completed"])),
    );
    rows[0].duration_s = 0;
    rows[1].duration_s = null;
    setup({ status: "succeeded", rows });
    for (const title of ["准备数据", "执行测试", "收尾结果"])
      expect(trigger(title)).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(trigger("准备数据"));
    const prepare = screen.getByRole("region", { name: "准备数据阶段详情" });
    expect(within(prepare).getByText("0 s")).toBeInTheDocument();
    expect(within(prepare).getByText("耗时未记录")).toBeInTheDocument();
    expect(within(prepare).getByText("2 s")).toBeInTheDocument();
  });

  it("does not animate completed groups while the Run terminal record is still pending", () => {
    setup({
      rows: records(
        Object.fromEntries(names.map((name) => [name, "completed"])),
      ),
    });
    for (const title of ["准备数据", "执行测试", "收尾结果"]) {
      expect(group(title)).toHaveAttribute("data-current", "false");
      expect(trigger(title)).toHaveAttribute("aria-expanded", "false");
    }
    expect(screen.queryByText("进行中")).not.toBeInTheDocument();
  });

  it("does not infer completion from a successful Run when stage evidence is absent", () => {
    setup({ status: "succeeded", rows: records({}, "not_recorded") });
    expect(screen.getByText(/阶段测量尚未记录/)).toBeInTheDocument();
    for (const title of ["准备数据", "执行测试", "收尾结果"])
      expect(group(title)).toHaveAttribute("data-status", "not_recorded");
    expect(screen.queryByText("已完成")).not.toBeInTheDocument();
    fireEvent.click(trigger("准备数据"));
    expect(
      within(
        screen.getByRole("region", { name: "准备数据阶段详情" }),
      ).getAllByText("尚未记录"),
    ).toHaveLength(3);
  });

  it("distinguishes not-started stages and unknown returned states", () => {
    const rows = records();
    rows[0].status = "unexpected_state";
    setup({ status: "created", rows });
    expect(group("执行测试")).toHaveAttribute("data-status", "not_started");
    expect(group("准备数据")).toHaveAttribute("data-status", "unknown");
    fireEvent.click(trigger("准备数据"));
    const prepare = screen.getByRole("region", { name: "准备数据阶段详情" });
    expect(within(prepare).getByText("状态未知")).toHaveAttribute(
      "title",
      "unexpected_state",
    );
    expect(within(prepare).getAllByText("尚未开始")).toHaveLength(2);
  });

  it.each(["failed", "cancelled"])(
    "preserves actual %s facts without assigning the Run result to every Stage",
    (status) => {
      const rows = activeRecords();
      rows[0].status = "started";
      rows[3].status = status;
      setup({ status, rows });
      expect(screen.getByRole("region", { name: "运行阶段" })).toHaveAttribute(
        "data-terminal",
        "true",
      );
      expect(group("执行测试")).toHaveAttribute("data-status", status);
      expect(group("准备数据")).toHaveAttribute("data-status", "unfinished");
      expect(group("执行测试")).toHaveAttribute("data-current", "false");
      fireEvent.click(trigger("准备数据"));
      expect(
        within(
          screen.getByRole("region", { name: "准备数据阶段详情" }),
        ).getByText("终态未记录"),
      ).toHaveAttribute("title", "started");
    },
  );

  it("retains explicit open/closed choices and keyboard focus when snapshots refresh", async () => {
    const view = setup();
    const button = trigger("执行测试");
    button.focus();
    expect(button).toHaveFocus();
    expect(button.tagName).toBe("BUTTON");
    expect(button).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(button);
    expect(button).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(button);
    expect(button).toHaveAttribute("aria-expanded", "false");
    await view.update(activeRecords());
    expect(trigger("执行测试")).toBe(button);
    expect(button).toHaveFocus();
    expect(button).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(button);
    await view.update(
      records(Object.fromEntries(names.map((name) => [name, "completed"]))),
    );
    expect(button).toHaveAttribute("aria-expanded", "true");
    await view.change({ run: { status: "succeeded" } });
    expect(button).toHaveAttribute("aria-expanded", "true");
  });

  it("resets manual expansion on Run identity change and never reuses another Run's stage rows", async () => {
    const view = setup();
    fireEvent.click(trigger("准备数据"));
    expect(trigger("准备数据")).toHaveAttribute("aria-expanded", "true");
    await view.change(
      { id: "run-b", run: { status: "created" } },
      records({}, "not_recorded"),
    );
    expect(trigger("准备数据")).toHaveAttribute("aria-expanded", "false");
    expect(group("准备数据")).toHaveAttribute("data-status", "not_recorded");
  });

  it("retains the previous snapshot on read failure and marks it stale", async () => {
    const view = setup();
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(JSON.stringify({ reason: "read_failed" }), {
            status: 500,
          }),
      ),
    );
    await act(async () => {
      await view.client.refetchQueries({
        queryKey: ["api", path("run-a", "stages")],
      });
    });
    expect(
      await screen.findByText("更新失败，当前显示上次成功读取的阶段记录。"),
    ).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "运行阶段" })).toHaveAttribute(
      "data-stale",
      "true",
    );
    expect(group("准备数据")).toHaveAttribute("data-status", "completed");
    expect(trigger("执行测试")).toHaveAttribute("aria-expanded", "false");
  });

  it("freezes presentation for paused or stale parent queries without altering recorded stages", async () => {
    const view = setup();
    await view.change({ paused: true });
    expect(screen.getByRole("region", { name: "运行阶段" })).toHaveAttribute(
      "data-paused",
      "true",
    );
    expect(
      screen.getByText("自动更新已暂停，阶段动画已停止。"),
    ).toBeInTheDocument();
    await view.change({ paused: false, stale: true });
    expect(screen.getByRole("region", { name: "运行阶段" })).toHaveAttribute(
      "data-stale",
      "true",
    );
    expect(group("执行测试")).toHaveAttribute("data-status", "started");
  });

  it("labels load phase as a plan position rather than measured progress", () => {
    setup({
      trials: [
        {
          trial_id: "trial-a",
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
    fireEvent.click(trigger("执行测试"));
    expect(screen.getByText("当前轮次：轮次 2")).toBeInTheDocument();
    expect(screen.getByText("计划位置：目标保持")).toBeInTheDocument();
    expect(screen.queryByText(/\d+%/)).not.toBeInTheDocument();
  });
});
