import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import LoadSchedule from "../src/LoadSchedule";
import type { Row } from "../src/api";

vi.mock("../src/Plot", () => ({
  default: ({
    rows,
    identity,
    observation,
    timeRegions,
  }: {
    rows: Row[];
    identity: string;
    observation?: unknown;
    timeRegions?: unknown;
  }) => (
    <div
      data-testid="load-plot"
      data-identity={identity}
      data-start={rows[0]?.time}
      data-rows={JSON.stringify(rows)}
      data-observation={JSON.stringify(observation)}
      data-regions={JSON.stringify(timeRegions)}
    />
  ),
}));
const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.forEach((c) => c.clear());
  clients.length = 0;
  vi.unstubAllGlobals();
});

it("shows the Session rate axis and retains a bucket overlapping the scheduling origin", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: URL) => {
      const metric = url.searchParams.get("metric");
      return new Response(
        JSON.stringify({
          items:
            metric === "actual_session_rate"
              ? [
                  {
                    time: 995000,
                    value: 4,
                    metric,
                    statistic: "value",
                    unit: "sessions/s",
                    availability: "available",
                  },
                ]
              : [],
        }),
      );
    }),
  );
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  const row = trial("session", 1000000);
  (row.load_schedule as Row).profile = {
    target_request_rate: 20,
    target_session_rate: 5,
  };
  render(
    <QueryClientProvider client={client}>
      <LoadSchedule id="run" trials={[row]} />
    </QueryClientProvider>,
  );
  await waitFor(() => {
    const plot = screen
      .getAllByTestId("load-plot")
      .find((el) =>
        el.getAttribute("data-identity")?.endsWith("-load-sessions"),
      );
    const rows = JSON.parse(plot?.getAttribute("data-rows") ?? "[]") as Row[];
    expect(
      rows.find(
        (item) =>
          item.metric === "actual_session_rate" &&
          item.series_kind !== "planned",
      ),
    ).toMatchObject({ time: 1000000, value: 4, unit: "sessions/s" });
    expect(
      rows.some(
        (item) =>
          item.series_kind === "planned" &&
          item.value === 5 &&
          item.unit === "sessions/s",
      ),
    ).toBe(true);
  });
});

const trial = (id: string, start: number): Row => ({
  trial_id: id,
  name: id,
  status: "succeeded",
  load_schedule: {
    profile: { target_concurrency: 8 },
    stage: "finished",
    ramp_up_s: 60,
    hold_s: 300,
    start_ms: start,
    hold_start_ms: start + 60000,
    hold_end_ms: start + 360000,
    hold_completed: true,
    hold_observed_duration_s: 300,
    drain_duration_ms: 4,
    window_cohorts: {
      hold: {
        carry_in_completions: 2,
        carry_out_completions: 1,
        deferred_admissions: 0,
      },
    },
  },
});

it("keeps hold results separate and changes the actual scheduling origin when switching Trial", async () => {
  const requests: URL[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: URL) => {
      requests.push(url);
      const window = url.searchParams.get("window");
      const items = window
        ? [
            {
              metric: "ttft",
              statistic: "p50",
              unit: "s",
              availability: "available",
              value: window === "hold" ? 0.02 : 0.1,
            },
          ]
        : [];
      return new Response(JSON.stringify({ items }));
    }),
  );
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  const trials = [trial("a", 1000000), trial("b", 5000000)];
  const view = render(
    <QueryClientProvider client={client}>
      <LoadSchedule id="run" trials={trials} selectedTrial="a" />
    </QueryClientProvider>,
  );
  await waitFor(() => expect(screen.getByText("0.02 s")).toBeTruthy());
  expect(screen.getByText("0.1 s")).toBeTruthy();
  await waitFor(() =>
    expect(
      screen.getAllByTestId("load-plot")[0].getAttribute("data-start"),
    ).toBe("1000000"),
  );
  expect(requests.some((u) => u.searchParams.get("window") === "hold")).toBe(
    true,
  );
  view.rerender(
    <QueryClientProvider client={client}>
      <LoadSchedule id="run" trials={trials} selectedTrial="b" />
    </QueryClientProvider>,
  );
  await waitFor(() =>
    expect(
      screen.getAllByTestId("load-plot")[0].getAttribute("data-start"),
    ).toBe("5000000"),
  );
  expect(
    screen
      .getAllByTestId("load-plot")
      .every((el) => el.getAttribute("data-identity")?.includes("-b-")),
  ).toBe(true);
});

it("does not substitute Trial creation time when the reliable load clock is absent", () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify({ items: [] }))),
  );
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  const row = trial("a", 1000000);
  const schedule = row.load_schedule as Row;
  delete schedule.start_ms;
  render(
    <QueryClientProvider client={client}>
      <LoadSchedule id="run" trials={[row]} />
    </QueryClientProvider>,
  );
  expect(screen.queryAllByTestId("load-plot")).toHaveLength(0);
  expect(screen.getByText(/真实调度起点或时钟尚未提交/)).toBeTruthy();
});

it("shares the live observation and omits the duplicate plan summary when embedded", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify({ items: [] }))),
  );
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  const observation = {
    at: 1012000,
    from: 1000000,
    to: 1020000,
  };
  render(
    <QueryClientProvider client={client}>
      <LoadSchedule
        id="run"
        trials={[trial("history", 1000000)]}
        observation={observation}
        embedded
      />
    </QueryClientProvider>,
  );
  await waitFor(() =>
    expect(screen.getAllByTestId("load-plot")).toHaveLength(2),
  );
  for (const plot of screen.getAllByTestId("load-plot"))
    expect(JSON.parse(plot.getAttribute("data-observation")!)).toEqual({
      ...observation,
      to: 1360000,
    });
  expect(screen.queryByLabelText("当前负载进度")).toBeNull();
  expect(screen.queryByRole("progressbar")).toBeNull();
  expect(screen.queryByRole("heading", { name: "爬坡与保持负载" })).toBeNull();
  expect(
    screen.getByRole("columnheader", { name: "目标保持 hold" }),
  ).toBeTruthy();
});

it("advances the planned load from server observations while keeping measured concurrency independent", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(
      async (url: URL) =>
        new Response(
          JSON.stringify({
            items:
              url.searchParams.get("metric") === "actual_in_flight_concurrency"
                ? [
                    {
                      time: 1000000,
                      value: 1.4,
                      availability: "available",
                      metric: "actual_in_flight_concurrency",
                    },
                    {
                      time: 1010000,
                      value: null,
                      availability: "unavailable",
                      unavailable_reason: "bucket_in_progress",
                      metric: "actual_in_flight_concurrency",
                    },
                  ]
                : [],
          }),
        ),
    ),
  );
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  const row = trial("live", 1000000);
  row.status = "running";
  Object.assign(row.load_schedule as Row, {
    stage: "ramp",
    elapsed_s: 20,
    position_ms: 1020000,
    planned_concurrency: 3,
    hold_completed: false,
  });
  const view = render(
    <QueryClientProvider client={client}>
      <LoadSchedule id="run" trials={[row]} />
    </QueryClientProvider>,
  );
  await waitFor(() => expect(screen.getByText("1.4")).toBeTruthy());
  expect(screen.queryByRole("progressbar")).toBeNull();
  await waitFor(() =>
    expect(
      screen.getAllByTestId("load-plot")[0].getAttribute("data-observation"),
    ).toBeNull(),
  );
  expect(
    screen.getAllByTestId("load-plot")[0].getAttribute("data-regions"),
  ).toContain("爬坡 · 60 秒");
  Object.assign(row.load_schedule as Row, {
    stage: "hold",
    elapsed_s: 65,
    position_ms: 1065000,
    planned_concurrency: 8,
  });
  view.rerender(
    <QueryClientProvider client={client}>
      <LoadSchedule id="run" trials={[row]} paused />
    </QueryClientProvider>,
  );
  expect(screen.getByText("保持", { selector: ".load-stage" })).toBeTruthy();
  expect(screen.getByText(/已暂停更新/)).toBeTruthy();
  expect(screen.queryByRole("progressbar")).toBeNull();
  expect(screen.getByText("1.4")).toBeTruthy();
  expect(
    screen.getAllByTestId("load-plot")[0].getAttribute("data-observation"),
  ).toBeNull();
});

it("freezes an early stop before the hold period and never presents the final target as achieved", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify({ items: [] }))),
  );
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  const row = trial("cancelled", 1000000);
  row.status = "cancelled";
  Object.assign(row.load_schedule as Row, {
    elapsed_s: 12,
    position_ms: 1012000,
    planned_concurrency: 2,
    hold_completed: false,
  });
  render(
    <QueryClientProvider client={client}>
      <LoadSchedule id="run" trials={[row]} />
    </QueryClientProvider>,
  );
  expect(screen.getByText("停止时计划并发")).toBeTruthy();
  expect(screen.getByText("保持未完整覆盖")).toBeTruthy();
  expect(screen.queryByRole("progressbar")).toBeNull();
  expect(screen.getByText(/12 \/ 360/)).toBeTruthy();
  await waitFor(() =>
    expect(
      screen.getAllByTestId("load-plot")[0].getAttribute("data-observation"),
    ).toBeNull(),
  );
});

it("does not manufacture live progress or zero concurrency when timing and observations are absent", () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify({ items: [] }))),
  );
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  const row = trial("unknown", 1000000);
  Object.assign(row.load_schedule as Row, {
    elapsed_s: null,
    position_ms: null,
    planned_concurrency: null,
  });
  render(
    <QueryClientProvider client={client}>
      <LoadSchedule id="run" trials={[row]} />
    </QueryClientProvider>,
  );
  expect(screen.queryByRole("progressbar")).toBeNull();
  expect(screen.getAllByText("尚未取得").length).toBe(3);
});
