import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useScenePlayback } from "../src/ScenePlayback";
import type { Row } from "../src/api";

// These are recorded bucket boundaries, deliberately not aligned to UTC seconds.
const START = 1_792_166_366_876;
const BUCKET = 10_000;
const CONCURRENCY = "actual_in_flight_concurrency";
const OUTPUT = "workload_completion";
const clients: QueryClient[] = [];
const observers = new Map<Element, IntersectionObserverCallback>();
let hidden = false;
let reduced = false;

function sample(
  metric: string,
  value: number | null,
  offset = 0,
  scope = "trial-a",
  reason?: string,
): Row {
  return {
    scope_id: scope,
    series: scope + ":value",
    metric,
    statistic: "value",
    window: "timeline",
    time: START + offset,
    end_time: START + offset + BUCKET,
    value,
    unit: metric === CONCURRENCY ? "requests" : "tok/s",
    availability: value === null ? "unavailable" : "available",
    ...(reason ? { unavailable_reason: reason } : {}),
  };
}

const history = () => [
  sample(CONCURRENCY, 1),
  sample(OUTPUT, 6.4),
  sample(CONCURRENCY, 0, BUCKET),
  sample(OUTPUT, 0, BUCKET),
];

beforeEach(() => {
  vi.useFakeTimers({
    toFake: [
      "setTimeout",
      "clearTimeout",
      "setInterval",
      "clearInterval",
      "performance",
    ],
  });
  hidden = false;
  reduced = false;
  vi.spyOn(document, "hidden", "get").mockImplementation(() => hidden);
  vi.stubGlobal("matchMedia", () => ({
    matches: reduced,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(private callback: IntersectionObserverCallback) {}
      observe(target: Element) {
        observers.set(target, this.callback);
        this.callback(
          [{ target, isIntersecting: true } as IntersectionObserverEntry],
          this as unknown as IntersectionObserver,
        );
      }
      disconnect() {
        for (const [target, callback] of observers)
          if (callback === this.callback) observers.delete(target);
      }
    },
  );
});

afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  observers.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

interface PlaybackProps {
  id: string;
  params: URLSearchParams;
  active: boolean;
}

function Harness(props: PlaybackProps) {
  const playback = useScenePlayback({
    ...props,
    scopeLabels: { "trial-a": "轮次 A", "trial-b": "轮次 B" },
  });
  return (
    <main ref={playback.ref}>
      {playback.panel}
      <output data-testid="playhead">
        {JSON.stringify(playback.playhead ?? null)}
      </output>
    </main>
  );
}

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

async function start({
  rows = history(),
  active = false,
  query = "",
  id = "run",
}: { rows?: Row[]; active?: boolean; query?: string; id?: string } = {}) {
  let serverRows = rows;
  let failedMetric: string | undefined;
  const read = vi.fn(async (input: URL | string) => {
    const url = new URL(String(input));
    const metric = url.searchParams.get("metric");
    if (metric === failedMetric)
      return new Response(JSON.stringify({ reason: "read_failed" }), {
        status: 500,
      });
    const trial = url.searchParams.get("trial");
    return new Response(
      JSON.stringify({
        items: serverRows.filter(
          (row) => row.metric === metric && (!trial || row.scope_id === trial),
        ),
        state: active ? "in_progress" : "final",
        committed_only: true,
      }),
    );
  });
  vi.stubGlobal("fetch", read);
  const client = new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
        staleTime: Infinity,
        gcTime: Infinity,
        refetchOnWindowFocus: false,
      },
    },
  });
  clients.push(client);
  let props = { id, params: new URLSearchParams(query), active };
  const provider = () => (
    <QueryClientProvider client={client}>
      <Harness {...props} />
    </QueryClientProvider>
  );
  const view = render(provider());
  await advance(20);
  return {
    ...view,
    read,
    client,
    setRows(next: Row[]) {
      serverRows = next;
    },
    fail(metric?: string) {
      failedMetric = metric;
    },
    async refresh() {
      await act(async () => {
        await client.refetchQueries({ type: "active" });
      });
      await advance(20);
    },
    async change(next: Partial<PlaybackProps>) {
      props = { ...props, ...next };
      view.rerender(provider());
      await advance(20);
    },
  };
}

function head(): {
  at: number;
  from: number;
  to: number;
  mode: string;
  playing: boolean;
} | null {
  return JSON.parse(screen.getByTestId("playhead").textContent || "null");
}

function frame(container: HTMLElement, scope: string) {
  const element = container.querySelector<HTMLElement>(
    `.traffic-frame[data-scope="${scope}"]`,
  );
  expect(element).not.toBeNull();
  return element!;
}

describe("recorded scene playback", () => {
  it("uses recorded bucket bounds and keeps overlapping Trial values separate on a shared intensity scale", async () => {
    const { container, read } = await start({
      rows: [
        sample(CONCURRENCY, 0.5),
        sample(OUTPUT, 6.4),
        sample(CONCURRENCY, 1, BUCKET),
        sample(OUTPUT, 0, BUCKET),
        sample(CONCURRENCY, 2, 0, "trial-b"),
        sample(OUTPUT, 28.8, 0, "trial-b"),
      ],
    });
    expect(head()).toEqual({
      at: START,
      from: START,
      to: START + 2 * BUCKET,
      mode: "replay",
      playing: true,
    });
    const slider = screen.getByRole("slider", { name: "历史回放进度" });
    expect(slider.getAttribute("min")).toBe(String(START));
    expect(slider.getAttribute("max")).toBe(String(START + 2 * BUCKET - 1));
    expect(container.querySelectorAll(".traffic-frame")).toHaveLength(2);
    const a = frame(container, "trial-a");
    const b = frame(container, "trial-b");
    expect(within(a).getByText("0.5")).toBeTruthy();
    expect(within(a).getByText("6.4")).toBeTruthy();
    expect(within(b).getByText("2", { exact: true })).toBeTruthy();
    expect(within(b).getByText("28.8")).toBeTruthy();
    expect(a.querySelectorAll(".traffic-stream .lit")).toHaveLength(4);
    expect(b.querySelectorAll(".traffic-stream .lit")).toHaveLength(16);
    expect(read).toHaveBeenCalledTimes(2);
    expect(
      read.mock.calls.map(([url]) =>
        new URL(String(url)).searchParams.get("statistics"),
      ),
    ).toEqual(["value", "value"]);
  });

  it("distinguishes observed zero, unavailable concurrency, and a missing bucket without interpolation", async () => {
    const { container } = await start({
      rows: [
        sample(CONCURRENCY, 0),
        sample(OUTPUT, 0),
        sample(CONCURRENCY, null, BUCKET, "trial-a", "bucket_in_progress"),
        sample(OUTPUT, 6.4, BUCKET),
        sample(CONCURRENCY, 2, 3 * BUCKET),
        sample(OUTPUT, 8, 3 * BUCKET),
      ],
    });
    expect(
      within(frame(container, "trial-a")).getByText("当前桶无在途负载"),
    ).toBeTruthy();
    expect(
      frame(container, "trial-a")
        .querySelector(".traffic-channel")
        ?.getAttribute("data-available"),
    ).toBe("true");
    const slider = screen.getByRole("slider", { name: "历史回放进度" });
    fireEvent.change(slider, { target: { value: START + BUCKET } });
    const unknown = frame(container, "trial-a");
    expect(within(unknown).getByText("当前桶未知")).toBeTruthy();
    expect(within(unknown).getByText("—", { exact: true })).toBeTruthy();
    expect(unknown.querySelectorAll(".traffic-stream .lit")).toHaveLength(0);
    expect(
      unknown.querySelector(".traffic-channel")?.getAttribute("data-available"),
    ).toBe("false");
    fireEvent.change(slider, { target: { value: START + 2 * BUCKET } });
    expect(container.querySelectorAll(".traffic-frame")).toHaveLength(0);
    expect(screen.getByText("此时刻没有已提交的时间桶")).toBeTruthy();
  });

  it("advances at 8×, pauses, seeks and loops locally without issuing per-frame requests", async () => {
    const { read } = await start();
    expect(
      (screen.getByRole("combobox", { name: "回放速度" }) as HTMLSelectElement)
        .value,
    ).toBe("8");
    await advance(1_000);
    expect(head()?.at).toBe(START + 8_000);
    fireEvent.click(screen.getByRole("button", { name: "Ⅱ 暂停回放" }));
    await advance(2_000);
    expect(head()?.at).toBe(START + 8_000);
    expect(head()?.playing).toBe(false);
    fireEvent.change(screen.getByRole("slider", { name: "历史回放进度" }), {
      target: { value: START },
    });
    fireEvent.click(screen.getByRole("button", { name: "▶ 播放回放" }));
    await advance(2_600);
    expect(head()?.at).toBe(START);
    fireEvent.change(screen.getByRole("combobox", { name: "回放速度" }), {
      target: { value: "2" },
    });
    await advance(1_000);
    expect(head()?.at).toBe(START + 2_000);
    fireEvent.click(screen.getByRole("button", { name: "完整曲线" }));
    expect(head()).toBeNull();
    await advance(5_000);
    expect(head()).toBeNull();
    expect(read).toHaveBeenCalledTimes(2);
  });

  it("preserves a measured zero peak while an entirely unavailable peak stays unknown", async () => {
    const view = await start({
      rows: [
        sample(CONCURRENCY, 0),
        sample(OUTPUT, 0),
        sample(CONCURRENCY, null, 0, "trial-b", "occupancy_not_observed"),
        sample(OUTPUT, 0, 0, "trial-b"),
      ],
    });
    const zero = frame(view.container, "trial-a");
    expect(within(zero).getByText("范围最大桶均值 0")).toBeTruthy();
    expect(zero.querySelectorAll(".traffic-stream .lit")).toHaveLength(0);
    await view.change({ params: new URLSearchParams({ trial: "trial-b" }) });
    const unknown = frame(view.container, "trial-b");
    expect(within(unknown).getByText("范围最大桶均值 —")).toBeTruthy();
    expect(unknown.querySelectorAll(".traffic-stream .lit")).toHaveLength(0);
  });

  it("resets playback on Run, Trial and time-range changes and passes the scope to both queries", async () => {
    const view = await start({
      rows: [
        ...history(),
        sample(CONCURRENCY, 2, 0, "trial-b"),
        sample(OUTPUT, 5, 0, "trial-b"),
      ],
    });
    fireEvent.change(screen.getByRole("slider", { name: "历史回放进度" }), {
      target: { value: START + 12_000 },
    });
    await view.change({
      id: "other-run",
      params: new URLSearchParams({
        trial: "trial-b",
        from: String(START + 2_000),
        to: String(START + 7_000),
      }),
    });
    expect(head()).toEqual({
      at: START + 2_000,
      from: START + 2_000,
      to: START + 7_000,
      mode: "replay",
      playing: true,
    });
    expect(view.container.querySelectorAll(".traffic-frame")).toHaveLength(1);
    expect(
      view.container
        .querySelector(".traffic-frame")
        ?.getAttribute("data-scope"),
    ).toBe("trial-b");
    const urls = view.read.mock.calls
      .slice(-2)
      .map(([url]) => new URL(String(url)));
    expect(
      urls.every((url) => url.pathname === "/api/runs/other-run/series"),
    ).toBe(true);
    expect(
      urls.every(
        (url) =>
          url.searchParams.get("trial") === "trial-b" &&
          url.searchParams.get("from") === String(START + 2_000) &&
          url.searchParams.get("to") === String(START + 7_000),
      ),
    ).toBe(true);
  });

  it("follows completed live buckets while pause freezes the cursor, and replaces corrected values", async () => {
    const view = await start({
      rows: [sample(CONCURRENCY, 1), sample(OUTPUT, 6.4)],
      active: true,
    });
    expect(head()?.mode).toBe("live");
    expect(head()?.at).toBe(START + BUCKET - 1);
    expect(screen.queryByRole("slider")).toBeNull();
    await advance(2_000);
    expect(head()?.at).toBe(START + BUCKET - 1);
    expect(view.read).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole("button", { name: "Ⅱ 暂停跟随" }));
    view.setRows([
      ...history(),
      sample(CONCURRENCY, null, 2 * BUCKET, "trial-a", "bucket_in_progress"),
      sample(OUTPUT, 8, 2 * BUCKET),
    ]);
    await view.refresh();
    expect(head()?.at).toBe(START + BUCKET - 1);
    expect(head()?.playing).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "▶ 跟随最新" }));
    expect(head()?.at).toBe(START + 2 * BUCKET - 1);
    expect(
      within(frame(view.container, "trial-a")).getByText("当前桶无在途负载"),
    ).toBeTruthy();
    view.setRows([
      ...history(),
      sample(CONCURRENCY, 1.25, 2 * BUCKET),
      sample(OUTPUT, 12, 2 * BUCKET),
    ]);
    await view.refresh();
    expect(view.container.querySelectorAll(".traffic-frame")).toHaveLength(1);
    expect(
      within(frame(view.container, "trial-a")).getByText("1.25"),
    ).toBeTruthy();
    expect(
      within(frame(view.container, "trial-a")).getByText("12", { exact: true }),
    ).toBeTruthy();
  });

  it("waits for a completed live bucket instead of animating the provisional tail", async () => {
    const view = await start({
      active: true,
      rows: [
        sample(CONCURRENCY, null, 0, "trial-a", "bucket_in_progress"),
        sample(OUTPUT, 6.4),
      ],
    });
    expect(head()).toBeNull();
    expect(screen.getByText("等待首个完整统计桶")).toBeTruthy();
    expect(
      screen
        .getByRole("button", { name: "Ⅱ 暂停跟随" })
        .hasAttribute("disabled"),
    ).toBe(true);
    expect(
      view.container
        .querySelector(".scene-traffic")
        ?.getAttribute("data-moving"),
    ).toBe("false");
    view.setRows([
      sample(CONCURRENCY, 1),
      sample(OUTPUT, 6.4),
      sample(CONCURRENCY, null, BUCKET, "trial-a", "bucket_in_progress"),
      sample(OUTPUT, 3.2, BUCKET),
    ]);
    await view.refresh();
    expect(head()?.at).toBe(START + BUCKET - 1);
    expect(head()?.playing).toBe(true);
    expect(
      view.container.querySelectorAll(".traffic-stream .lit").length,
    ).toBeGreaterThan(0);
    expect(
      within(frame(view.container, "trial-a")).getByText("6.4", {
        exact: true,
      }),
    ).toBeTruthy();
  });

  it("preserves unknown completed live buckets rather than reusing an older known value", async () => {
    const view = await start({
      active: true,
      rows: [
        sample(CONCURRENCY, 1),
        sample(OUTPUT, 6.4),
        sample(CONCURRENCY, null, BUCKET, "trial-a", "occupancy_not_observed"),
        sample(OUTPUT, 3.2, BUCKET),
        sample(CONCURRENCY, null, 2 * BUCKET, "trial-a", "bucket_in_progress"),
        sample(OUTPUT, 1.6, 2 * BUCKET),
      ],
    });
    expect(head()?.at).toBe(START + 2 * BUCKET - 1);
    expect(
      within(frame(view.container, "trial-a")).getByText("当前桶未知"),
    ).toBeTruthy();
    expect(
      view.container.querySelectorAll(".traffic-stream .lit"),
    ).toHaveLength(0);
  });

  it("holds the last live cursor on a read error even when the other series publishes a later bucket", async () => {
    const view = await start({
      rows: [sample(CONCURRENCY, 1), sample(OUTPUT, 6.4)],
      active: true,
    });
    view.fail(CONCURRENCY);
    view.setRows([...history(), sample(OUTPUT, 8, 2 * BUCKET)]);
    await view.refresh();
    expect(screen.getByText("更新失败 · 动画暂停")).toBeTruthy();
    expect(head()?.at).toBe(START + BUCKET - 1);
    expect(head()?.playing).toBe(false);
    expect(
      within(frame(view.container, "trial-a")).getByText("1", { exact: true }),
    ).toBeTruthy();
    await advance(5_000);
    expect(head()?.at).toBe(START + BUCKET - 1);
    view.fail();
    view.setRows([
      ...history(),
      sample(CONCURRENCY, 1.5, 2 * BUCKET),
      sample(OUTPUT, 8, 2 * BUCKET),
    ]);
    await view.refresh();
    expect(screen.queryByText("更新失败 · 动画暂停")).toBeNull();
    expect(head()?.at).toBe(START + 3 * BUCKET - 1);
    expect(head()?.playing).toBe(true);
  });

  it("pauses while the document or panel is hidden and resumes without elapsed-time catch-up", async () => {
    const view = await start();
    await advance(400);
    const before = head()?.at;
    act(() => {
      hidden = true;
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await advance(5_000);
    act(() => {
      hidden = false;
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(head()?.at).toBe(before);
    await advance(200);
    expect(head()?.at).toBe(before! + 1_600);
    const after = head()?.at;
    act(() => {
      for (const [target, callback] of observers)
        callback(
          [{ target, isIntersecting: false } as IntersectionObserverEntry],
          {} as IntersectionObserver,
        );
    });
    await advance(5_000);
    act(() => {
      for (const [target, callback] of observers)
        callback(
          [{ target, isIntersecting: true } as IntersectionObserverEntry],
          {} as IntersectionObserver,
        );
    });
    expect(head()?.at).toBe(after);
    await advance(200);
    expect(head()?.at).toBe(after! + 1_600);
    expect(view.read).toHaveBeenCalledTimes(2);
  });

  it("starts in a static full-curve view when reduced motion is preferred", async () => {
    reduced = true;
    const view = await start();
    expect(head()).toBeNull();
    expect(screen.getByText("历史完整曲线")).toBeTruthy();
    expect(
      screen
        .getByRole("button", { name: "完整曲线" })
        .getAttribute("aria-pressed"),
    ).toBe("true");
    expect(
      screen
        .getByRole("region", { name: "并发与输出动态" })
        .getAttribute("data-moving"),
    ).toBe("false");
    await advance(10_000);
    expect(head()).toBeNull();
    expect(view.read).toHaveBeenCalledTimes(2);
  });

  it("does not invent a playable timeline or a zero load when no timed samples were recorded", async () => {
    const view = await start({ rows: [] });
    expect(head()).toBeNull();
    expect(
      screen
        .getByRole("slider", { name: "历史回放进度" })
        .hasAttribute("disabled"),
    ).toBe(true);
    expect(
      screen
        .getByRole("button", { name: "Ⅱ 暂停回放" })
        .hasAttribute("disabled"),
    ).toBe(true);
    expect(screen.getByText("此时刻没有已提交的时间桶")).toBeTruthy();
    expect(view.container.querySelectorAll(".traffic-frame")).toHaveLength(0);
    await advance(10_000);
    expect(head()).toBeNull();
    expect(view.read).toHaveBeenCalledTimes(2);
  });
});
