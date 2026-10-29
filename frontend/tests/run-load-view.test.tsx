import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RunLoadView } from "../src/SceneCharts";
import type { Row } from "../src/api";

vi.mock("../src/Plot", () => ({
  default: ({ title, rows }: { title: string; rows: Row[] }) => (
    <div data-testid="load-plot" data-rows={JSON.stringify(rows)}>
      {title}
    </div>
  ),
}));
const START = 1_792_166_366_876;
const clients: QueryClient[] = [];
beforeEach(() => {
  vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  vi.stubGlobal("matchMedia", () => ({
    matches: true,
    addEventListener() {},
    removeEventListener() {},
  }));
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
});

function trial(id: string, load = false): Row {
  const profile = {
    mode: "turn-closed-loop",
    target_concurrency: 4,
    ...(load ? { load: { ramp_up_s: 20, hold_s: 20 } } : {}),
  };
  return {
    trial_id: id,
    status: "succeeded",
    name: id,
    load_profile: profile,
    ...(load
      ? {
          load_schedule: {
            profile,
            stage: "finished",
            start_ms: START,
            hold_start_ms: START + 20000,
            hold_end_ms: START + 40000,
            ramp_up_s: 20,
            hold_s: 20,
            elapsed_s: 40,
            position_ms: START + 40000,
            hold_completed: true,
            hold_observed_duration_s: 20,
            drain_duration_ms: 1,
          },
        }
      : {}),
  };
}

function mount(trials: Row[], selected = "", active = false) {
  const reads: URL[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: URL) => {
      const url = new URL(String(input));
      reads.push(url);
      if (url.pathname.endsWith("/metrics"))
        return new Response(
          JSON.stringify({
            items: [
              {
                metric: "ttft",
                statistic: "p50",
                availability: "available",
                unit: "s",
                value: url.searchParams.get("window") === "hold" ? 0.02 : 0.1,
              },
            ],
          }),
        );
      const metric = url.searchParams.get("metric");
      const scope = url.searchParams.get("trial");
      return new Response(
        JSON.stringify({
          items: trials
            .filter((row) => !scope || row.trial_id === scope)
            .map((row) => ({
              scope_id: row.trial_id,
              series: `${row.trial_id}:value`,
              metric,
              statistic: "value",
              time: START,
              end_time: START + 10000,
              value: metric === "workload_completion" ? 8 : 1,
              availability: "available",
              unit: metric === "workload_completion" ? "tok/s" : "requests",
            })),
        }),
      );
    }),
  );
  const client = new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
        staleTime: Infinity,
        refetchOnWindowFocus: false,
      },
    },
  });
  clients.push(client);
  return {
    reads,
    ...render(
      <QueryClientProvider client={client}>
        <RunLoadView
          id="run"
          params={new URLSearchParams(selected ? { trial: selected } : {})}
          trials={trials}
          active={active}
        />
      </QueryClientProvider>,
    ),
  };
}

it("renders the shared actual and target trend without a ramp or hold plan", async () => {
  const view = mount([trial("fixed")]);
  await screen.findByText("目标与实际负载");
  const rows = JSON.parse(
    screen.getByTestId("load-plot").getAttribute("data-rows")!,
  ) as Row[];
  expect(
    rows
      .filter((row) => row.series_kind === "planned")
      .map((row) => [row.time, row.value]),
  ).toEqual([
    [START, 4],
    [START + 10000, 4],
  ]);
  expect(screen.getByRole("heading", { name: "负载与响应" })).toBeTruthy();
  expect(screen.getByText("数值为最近采样 · 非全程汇总")).toBeTruthy();
  expect(screen.getByText("请求进入")).toBeTruthy();
  expect(screen.getByText("响应完成")).toBeTruthy();
  expect(screen.getByText("请求阶段明细").closest("details")?.open).toBe(false);
  expect(screen.queryByText("负载曲线与保持统计")).toBeNull();
  await waitFor(() => expect(view.reads).toHaveLength(6));
});

it("shows a selected finished Trial as a complete curve while the enclosing Run is still active", async () => {
  const view = mount(
    [trial("finished"), { ...trial("running"), status: "running" }],
    "finished",
    true,
  );
  await screen.findByText("目标与实际负载");
  expect(screen.getByText("完整曲线")).toBeTruthy();
  expect(screen.queryByRole("combobox", { name: "回放速度" })).toBeNull();
  expect(screen.queryByRole("slider")).toBeNull();
  expect(
    screen.queryByRole("button", { name: /播放|回放|跟随|完整曲线/ }),
  ).toBeNull();
  expect(screen.queryByText("实时 · 1×")).toBeNull();
  expect(
    view.reads.every((url) => url.searchParams.get("trial") === "finished"),
  ).toBe(true);
});

it("loads the detailed plan charts and hold metrics only after expanding their shared section", async () => {
  const view = mount([trial("ramp", true)], "ramp");
  await screen.findByText("目标与实际负载");
  expect(view.reads.some((url) => url.pathname.endsWith("/metrics"))).toBe(
    false,
  );
  expect(
    view.reads.some((url) => url.searchParams.get("metric") === "admitted_rps"),
  ).toBe(false);
  expect(screen.getAllByTestId("load-plot")).toHaveLength(1);
  expect(screen.getByText("负载曲线与保持统计").closest("details")?.open).toBe(
    false,
  );
  fireEvent.click(screen.getByText("负载曲线与保持统计"));
  await screen.findByText("0.02 s");
  expect(screen.getByText("0.1 s")).toBeTruthy();
  expect(
    new Set(
      view.reads
        .filter((url) => url.pathname.endsWith("/metrics"))
        .map((url) => url.searchParams.get("window")),
    ),
  ).toEqual(new Set(["hold", "overall"]));
  expect(
    view.reads.some((url) => url.searchParams.get("metric") === "admitted_rps"),
  ).toBe(true);
  expect(screen.queryByLabelText("当前负载进度")).toBeNull();
  expect(
    screen.queryByRole("progressbar", { name: "爬坡与保持进度" }),
  ).toBeNull();
});

it("keeps all Trials in separate response lanes and requests explicit scope for plan details", async () => {
  const view = mount([trial("a", true), trial("b", true)]);
  await waitFor(() =>
    expect(view.container.querySelectorAll(".traffic-frame")).toHaveLength(2),
  );
  expect(
    screen.getByText("选择一个测试轮次，查看对应的负载计划与保持统计。"),
  ).toBeTruthy();
  expect(screen.queryByText("负载曲线与保持统计")).toBeNull();
  expect(view.reads.some((url) => url.pathname.endsWith("/metrics"))).toBe(
    false,
  );
});
