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
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import DeskDiagnostics from "../src/DeskDiagnostics";

let visibility: (visible: boolean) => void;
const clients: QueryClient[] = [];
beforeEach(() => {
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(callback: (entries: { isIntersecting: boolean }[]) => void) {
        visibility = (visible) => callback([{ isIntersecting: visible }]);
      }
      observe() {}
      disconnect() {}
    },
  );
});
afterEach(() => {
  cleanup();
  clients.forEach((client) => client.clear());
  clients.length = 0;
  vi.unstubAllGlobals();
});

const topData = {
  items: [
    {
      turn_id: "slow-turn",
      request: "Trial 2 / Session 20 / Turn 1",
      status: "succeeded",
      input_tokens: 50,
      output_tokens: 5,
      metrics: [
        {
          metric: "ttft",
          statistic: "value",
          value: 0.125,
          unit: "s",
          availability: "available",
        },
        {
          metric: "tpot",
          statistic: "value",
          value: 10,
          unit: "ms",
          availability: "available",
        },
        {
          metric: "e2e",
          statistic: "value",
          value: 2,
          unit: "s",
          availability: "available",
        },
        {
          metric: "itl",
          statistic: "am",
          value: null,
          unit: "ms",
          availability: "unavailable",
          reason: "insufficient_output_events",
        },
      ],
    },
  ],
};
const monitorData = {
  items: [
    {
      group: "client",
      name: "工具自身",
      state: "available",
      series: [
        {
          metric: "rss_bytes",
          name: "RSS",
          value: 1048576,
          unit: "bytes",
          labels: { process: "host" },
          state: "available",
          points: [
            { time: 100, value: 0 },
            { time: 200, value: 1048576 },
          ],
        },
        {
          metric: "loop_lag_seconds",
          name: "事件循环延迟",
          value: 0.004,
          unit: "s",
          labels: { process: "host" },
          state: "stale",
          points: [{ time: 100, value: 0.004 }],
        },
      ],
    },
    {
      group: "service",
      name: "推理服务",
      state: "backend_unreachable",
      series: [],
    },
    { group: "gpu", name: "GPU", state: "expired", series: [] },
  ],
};

function setup(
  fetch: ReturnType<typeof vi.fn>,
  query = "trial=trial&from=100&to=200",
) {
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  clients.push(client);
  const content = (query: string) => (
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <DeskDiagnostics
          id="run"
          params={new URLSearchParams(query)}
          activity={<div data-testid="activity-chart">辅助活动图</div>}
        />
      </MemoryRouter>
    </QueryClientProvider>
  );
  const view = render(content(query));
  return {
    ...view,
    client,
    scope: (query: string) => view.rerender(content(query)),
  };
}
const response = (data: object) => new Response(JSON.stringify(data));

describe("Desk diagnostics", () => {
  it("groups only explicitly unconfigured monitors and preserves each scoped entry", async () => {
    const fetch = vi.fn(async (url: URL) =>
      response(
        url.pathname.endsWith("/request-top")
          ? topData
          : {
              items: ["service", "gpu", "client"].map((group) => ({
                group,
                state: "not_configured",
                series: [],
              })),
            },
      ),
    );
    setup(fetch);
    expect(screen.queryByRole("group", { name: "监控采集未配置" })).toBeNull();
    act(() => visibility(true));
    const summary = await screen.findByRole("group", {
      name: "监控采集未配置",
    });
    expect(within(summary).getAllByText("未配置采集")).toHaveLength(3);
    for (const [name, section] of [
      ["推理服务", "service"],
      ["GPU", "gpu"],
      ["工具自身", "client"],
    ]) {
      const panel = within(summary).getByRole("region", {
        name: `${name}监控`,
      });
      const link = within(panel).getByRole("link", { name: "展开 ↗" });
      const target = new URL(link.getAttribute("href")!, "http://test");
      expect(target.pathname).toBe("/runs/run/diagnostics");
      expect(Object.fromEntries(target.searchParams)).toEqual({
        trial: "trial",
        from: "100",
        to: "200",
        section,
      });
    }
    expect(within(summary).queryByText(/末五分钟/)).toBeNull();
  });

  it("takes one visible Top snapshot, excludes it from Run active refresh, and preserves scope on deep links", async () => {
    const fetch = vi.fn(async (url: URL) =>
      response(url.pathname.endsWith("/request-top") ? topData : monitorData),
    );
    const view = setup(fetch);
    expect(fetch).not.toHaveBeenCalled();
    act(() => visibility(true));
    await screen.findByRole("list", { name: "所选范围 E2E 最慢请求" });
    expect(screen.getByText("2,000 ms")).toBeTruthy();
    expect(screen.getByText("1 MiB")).toBeTruthy();
    expect(screen.getByText("4 ms")).toBeTruthy();
    expect(screen.getByText("监控后端不可达")).toBeTruthy();
    expect(screen.getByText("超出七天诊断保留期")).toBeTruthy();
    expect(screen.queryByRole("group", { name: "监控采集未配置" })).toBeNull();
    const link = screen.getByRole("link", {
      name: /Trial 2 \/ Session 20 \/ Turn 1/,
    });
    expect(link.getAttribute("title")).toContain("TTFT: 125 ms");
    expect(link.getAttribute("title")).toContain("缓存 token: —");
    expect(screen.queryByRole("table")).toBeNull();
    const target = new URL(link.getAttribute("href")!, "http://test");
    expect(target.pathname).toBe("/runs/run/requests");
    expect(Object.fromEntries(target.searchParams)).toMatchObject({
      trial: "trial",
      from: "100",
      to: "200",
      selected_turn: "slow-turn",
    });
    const topReads = () =>
      fetch.mock.calls.filter(([url]) => url.pathname.endsWith("/request-top"))
        .length;
    expect(topReads()).toBe(1);
    await act(() => view.client.refetchQueries({ type: "active" }));
    expect(topReads()).toBe(1);
    expect(
      fetch.mock.calls.filter(([url]) => url.pathname.endsWith("/monitor")),
    ).toHaveLength(2);
    act(() => visibility(false));
    act(() => visibility(true));
    expect(topReads()).toBe(1);
    fireEvent.click(screen.getByRole("button", { name: "刷新 Top" }));
    await waitFor(() => expect(topReads()).toBe(2));
    expect(screen.getByText(/查询时间/)).toBeTruthy();
    view.scope("trial=other&from=300&to=400");
    await waitFor(() => expect(topReads()).toBe(3));
    const latest = fetch.mock.calls
      .filter(([url]) => url.pathname.endsWith("/request-top"))
      .at(-1)![0];
    expect(Object.fromEntries(latest.searchParams)).toEqual({
      trial: "other",
      from: "300",
      to: "400",
    });
    expect(view.container.querySelector("iframe")).toBeNull();
  });

  it("revokes a snapshot on 410 and does not retry merely by scrolling into view", async () => {
    let expired = false;
    const fetch = vi.fn(async (url: URL) =>
      url.pathname.endsWith("/request-top")
        ? expired
          ? new Response('{"reason":"detail_expired"}', { status: 410 })
          : response(topData)
        : response(monitorData),
    );
    setup(fetch);
    act(() => visibility(true));
    await screen.findByRole("list", { name: "所选范围 E2E 最慢请求" });
    expired = true;
    fireEvent.click(screen.getByRole("button", { name: "刷新 Top" }));
    await screen.findByRole("alert");
    expect(
      screen.queryByRole("list", { name: "所选范围 E2E 最慢请求" }),
    ).toBeNull();
    const before = fetch.mock.calls.length;
    act(() => visibility(false));
    act(() => visibility(true));
    await act(async () => {});
    expect(fetch.mock.calls).toHaveLength(before);
  });

  it("cancels an in-flight snapshot on unmount", async () => {
    let signal: AbortSignal | undefined;
    const fetch = vi.fn((url: URL, init: RequestInit) => {
      if (url.pathname.endsWith("/request-top")) {
        signal = init.signal ?? undefined;
        return new Promise<Response>((_, reject) =>
          signal?.addEventListener("abort", () =>
            reject(new DOMException("Aborted", "AbortError")),
          ),
        );
      }
      return Promise.resolve(response(monitorData));
    });
    const view = setup(fetch);
    act(() => visibility(true));
    await waitFor(() => expect(signal).toBeDefined());
    view.unmount();
    expect(signal?.aborted).toBe(true);
  });

  it("places the supplied activity beside a five-row brief and service, GPU and client in separate ordered panels", async () => {
    const five = {
      items: Array.from({ length: 5 }, (_, i) => ({
        ...topData.items[0],
        turn_id: `turn-${i}`,
        source_record: i + 1,
        request: `Trial 1 / Session ${i + 1} / Turn 1`,
      })),
    };
    const fetch = vi.fn(async (url: URL) =>
      response(url.pathname.endsWith("/request-top") ? five : monitorData),
    );
    const view = setup(fetch);
    act(() => visibility(true));
    const list = await screen.findByRole("list", {
      name: "所选范围 E2E 最慢请求",
    });
    expect(list.children).toHaveLength(5);
    expect(
      screen.getByTestId("activity-chart").closest(".desk-upper-row"),
    ).toBeTruthy();
    expect(
      view.container.querySelector(".desk-upper-row")?.children,
    ).toHaveLength(2);
    const panels = view.container.querySelector(".desk-monitor-grid")!.children;
    expect(
      [...panels].map((panel) => panel.getAttribute("aria-label")),
    ).toEqual(["推理服务监控", "GPU监控", "工具自身监控"]);
    expect(screen.getByText("Trial 1 / Session 1 / Turn 1")).toBeTruthy();
    expect(
      screen
        .getByRole("link", { name: /Trial 1 \/ Session 1 \/ Turn 1，E2E/ })
        .getAttribute("title"),
    ).toContain("Trial 1 / Session 1 / Turn 1");
  });
});
