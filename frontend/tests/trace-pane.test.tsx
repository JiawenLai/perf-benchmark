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
import { MemoryRouter } from "react-router-dom";
import TracePane from "../src/TracePane";
import type { Row } from "../src/api";
import type { TraceInterval } from "../src/TraceWaterfall";

const originalScrollIntoView = Object.getOwnPropertyDescriptor(
  HTMLElement.prototype,
  "scrollIntoView",
);
const scrollIntoView = vi.fn();
beforeEach(() => {
  scrollIntoView.mockClear();
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", {
    configurable: true,
    value: scrollIntoView,
  });
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(360);
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(740);
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(740);
});

const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.forEach((client) => client.clear());
  clients.length = 0;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  if (originalScrollIntoView)
    Object.defineProperty(
      HTMLElement.prototype,
      "scrollIntoView",
      originalScrollIntoView,
    );
  else Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView");
});

const intervalLabel = "客户端等待首输出";

function pane(
  query = "",
  state = "committed_turn_attempts",
  intervals: TraceInterval[] = [
    {
      id: "turn:2:first_output_wait",
      turn_id: "turn",
      attempt: 2,
      phase: "first_output_wait",
      label: intervalLabel,
      status: "succeeded",
      source: "client_observed",
      request: "Trial 1 / Session 2 / Turn 1",
      start: 1000,
      end: 1120,
      duration_ms: 120,
    },
  ],
  traceExport = false,
  requestOverrides: Row = {},
) {
  let failTimeline = false;
  const requestFacts = {
    cached_tokens: 0,
    metrics: [
      {
        metric: "ttft",
        statistic: "value",
        value: null,
        unit: "s",
        availability: "unavailable",
        reason: "non_streaming_response",
      },
      {
        metric: "e2e",
        statistic: "value",
        value: 0.85,
        unit: "s",
        availability: "available",
      },
      {
        metric: "tpot",
        statistic: "value",
        value: 23.5,
        unit: "ms",
        availability: "available",
      },
      {
        metric: "itl",
        statistic: "am",
        value: 7.125,
        unit: "ms",
        availability: "available",
      },
      {
        metric: "itl",
        statistic: "p99",
        value: 123,
        unit: "ms",
        availability: "available",
      },
      {
        metric: "input_tokens",
        statistic: "value",
        value: 1042,
        unit: "tokens",
        availability: "available",
        source: "server_usage",
      },
      {
        metric: "output_tokens",
        statistic: "value",
        value: 96,
        unit: "tokens",
        availability: "available",
        source: "server_usage",
      },
    ],
    ...requestOverrides,
  };
  const fetch = vi.fn(async (url: URL) => {
    if (url.pathname.endsWith("/requests")) {
      const offset = Number(url.searchParams.get("offset") ?? 0);
      return new Response(
        JSON.stringify({
          items: [
            {
              turn_id: offset ? `turn-${offset + 1}` : "turn",
              request: `Trial 1 / Session 2 / Turn ${offset + 1}`,
              status: "succeeded",
              source_record: offset + 3,
              ttft: null,
              ttft_reason: "non_streaming_response",
              e2e: 0.85,
              e2e_unit: "s",
              ...requestFacts,
            },
          ],
          total: 9,
        }),
      );
    }
    if (url.pathname.endsWith("/turn"))
      return new Response(
        JSON.stringify({
          items: [
            {
              trace_url: "/explore?trace=turn",
              cached_tokens: requestFacts.cached_tokens,
            },
          ],
          metrics: requestFacts.metrics,
        }),
      );
    if (url.pathname.endsWith("/timeline")) {
      if (failTimeline)
        return new Response('{"reason":"invalid_scope"}', { status: 400 });
      return new Response(
        JSON.stringify({
          items: state === "committed_turn_attempts" ? intervals : [],
          coverage:
            state === "committed_turn_attempts"
              ? [
                  {
                    turn_id: "turn",
                    attempt: 2,
                    status: "succeeded",
                    first_output_wait_ms: 120,
                    output_receive_span_ms: 340,
                    captured_outputs: 12,
                    total_outputs: 20,
                    truncated: true,
                    output_evidence: "已截断",
                    detail_url:
                      "/d/perf-run?var-selected_turn=turn&var-timeline_page=1",
                  },
                ]
              : [],
          summary: [
            {
              state,
              trace_mode: "debug",
              trace_export: traceExport,
              sample_rate: 1,
              pages: 2,
              remaining_attempts: true,
            },
          ],
        }),
      );
    }
    return new Response('{"items":[]}');
  });
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  clients.push(client);
  const onRequest = vi.fn();
  const onStatus = vi.fn();
  const onDiagnostic = vi.fn();
  const component = (query: string) => (
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <TracePane
          id="run"
          params={new URLSearchParams(query)}
          onRequest={onRequest}
          onStatus={onStatus}
          onDiagnostic={onDiagnostic}
        />
      </QueryClientProvider>
    </MemoryRouter>
  );
  const view = render(component(query));
  return {
    ...view,
    client,
    fetch,
    onRequest,
    onStatus,
    onDiagnostic,
    rerenderQuery: (query: string) => view.rerender(component(query)),
    fail: () => {
      failTimeline = true;
    },
  };
}

describe("Trace evidence pane", () => {
  it("reveals and focuses a newly selected mobile request once while refresh and timeline paging keep the reading position", async () => {
    vi.stubGlobal("innerWidth", 390);
    const view = pane("trial=t&from=10&to=20");
    await screen.findByRole("button", {
      name: /Trial 1 \/ Session 2 \/ Turn 1/,
    });
    expect(scrollIntoView).not.toHaveBeenCalled();
    view.rerenderQuery("trial=t&from=10&to=20&selected_turn=turn");
    const heading = screen.getByRole("heading", { name: "客户端终态区间" });
    await waitFor(() => expect(heading).toHaveFocus());
    expect(scrollIntoView).toHaveBeenCalledExactlyOnceWith({
      block: "start",
      behavior: "instant",
    });
    expect(scrollIntoView.mock.instances[0]).toBe(heading);
    await act(async () => {
      await view.client.invalidateQueries({ queryKey: ["api"] });
    });
    view.rerenderQuery(
      "trial=t&from=10&to=20&selected_turn=turn&timeline_page=1",
    );
    await waitFor(() =>
      expect(
        view.fetch.mock.calls.some(
          ([url]) => url.searchParams.get("timeline_page") === "1",
        ),
      ).toBe(true),
    );
    expect(scrollIntoView).toHaveBeenCalledTimes(1);
    view.rerenderQuery("trial=t&from=10&to=20&selected_turn=turn-2");
    await waitFor(() => expect(scrollIntoView).toHaveBeenCalledTimes(2));
    expect(heading).toHaveFocus();
  });
  it("reveals an initial mobile request deep link after its request list is ready", async () => {
    vi.stubGlobal("innerWidth", 390);
    pane("selected_turn=turn");
    const heading = screen.getByRole("heading", { name: "客户端终态区间" });
    await waitFor(() => expect(heading).toHaveFocus());
    expect(scrollIntoView).toHaveBeenCalledTimes(1);
    expect(scrollIntoView.mock.instances[0]).toBe(heading);
  });
  it("keeps desktop focus and scroll position when a request is selected", async () => {
    vi.stubGlobal("innerWidth", 1440);
    const view = pane();
    await screen.findByRole("button", {
      name: /Trial 1 \/ Session 2 \/ Turn 1/,
    });
    view.rerenderQuery("selected_turn=turn");
    await screen.findByRole("group", { name: "当前选择的请求" });
    expect(
      screen.getByRole("heading", { name: "客户端终态区间" }),
    ).not.toHaveFocus();
    expect(scrollIntoView).not.toHaveBeenCalled();
  });
  it("keeps request filters and the complete list link beside the request slice", async () => {
    const query =
      "trial=trial&from=100&to=200&status=succeeded&selected_turn=turn";
    const view = pane(query);
    const status = screen.getByRole("combobox", { name: "请求状态" });
    expect((status as HTMLSelectElement).value).toBe("succeeded");
    fireEvent.change(status, { target: { value: "failed" } });
    expect(view.onStatus).toHaveBeenCalledWith("failed");
    expect(
      screen.getByRole("link", { name: "完整请求列表" }).getAttribute("href"),
    ).toBe(`/runs/run/requests?${query}`);
    await screen.findByRole("button", {
      name: `查看 Attempt 2 · ${intervalLabel}`,
    });
  });

  it("reads a scoped request slice, keeps units and availability, and defers Trace until selection", async () => {
    const view = pane("trial=trial&from=100&to=200&status=succeeded");
    expect(screen.getByText("当前筛选 · 已提交条数未取得")).toBeTruthy();
    const card = await screen.findByRole("button", {
      name: /Trial 1 \/ Session 2 \/ Turn 1/,
    });
    expect(screen.getByText("0.85 s")).toBeTruthy();
    expect(within(card).getByText("23.5 ms")).toBeTruthy();
    expect(within(card).getByText("ITL Mean")).toBeTruthy();
    expect(within(card).getByText("7.125 ms")).toBeTruthy();
    expect(within(card).queryByText("123 ms")).toBeNull();
    expect(within(card).getByText("1,042").title).toBe("服务端用量");
    expect(within(card).getByText("96")).toBeTruthy();
    expect(
      card.querySelector('[data-metric="cached_tokens"]')?.textContent,
    ).toBe("缓存 Token0");
    expect(screen.getByText("非流式响应，无法计算逐输出指标")).toBeTruthy();
    expect(view.fetch.mock.calls).toHaveLength(1);
    expect(
      Object.fromEntries(view.fetch.mock.calls[0][0].searchParams),
    ).toEqual({
      trial: "trial",
      from: "100",
      to: "200",
      status: "succeeded",
      offset: "0",
      page_size: "6",
    });
    expect(screen.getByText("按请求顺序 · 每页 6 条")).toBeTruthy();
    expect(screen.getByText("当前筛选 · 已提交 9 条")).toBeTruthy();
    fireEvent.click(card);
    expect(view.onRequest).toHaveBeenCalledWith("turn");
    expect(view.fetch.mock.calls).toHaveLength(1);
  });

  it("distinguishes unreported cache and historical ITL from measured zero without detail queries", async () => {
    const view = pane("", "trace_disabled", undefined, false, {
      cached_tokens: null,
      metrics: [
        {
          metric: "input_tokens",
          statistic: "value",
          value: 0,
          unit: "tokens",
          availability: "available",
        },
        {
          metric: "output_tokens",
          statistic: "value",
          value: 0,
          unit: "tokens",
          availability: "unavailable",
          reason: "usage_not_reported",
        },
      ],
    });
    const card = await screen.findByRole("button", {
      name: /Trial 1 \/ Session 2 \/ Turn 1/,
    });
    expect(
      card.querySelector('[data-metric="input_tokens"]')?.textContent,
    ).toBe("输入 Token0");
    expect(
      card.querySelector('[data-metric="output_tokens"]')?.textContent,
    ).toContain("—服务未返回 token 用量");
    expect(
      card.querySelector('[data-metric="cached_tokens"]')?.textContent,
    ).toBe("缓存 Token—服务未上报缓存用量");
    expect(card.querySelector('[data-metric="itl"]')?.textContent).toBe(
      "ITL Mean—未记录单次统计",
    );
    expect(view.fetch.mock.calls).toHaveLength(1);
  });

  it("paginates the scoped request slice without replacing selected evidence", async () => {
    const view = pane(
      "trial=trial&from=100&to=200&status=succeeded&selected_turn=turn",
    );
    await screen.findByRole("button", {
      name: `查看 Attempt 2 · ${intervalLabel}`,
    });
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    await screen.findByRole("button", {
      name: /Trial 1 \/ Session 2 \/ Turn 7/,
    });
    expect(screen.getByText("当前分页不含此请求")).toBeTruthy();
    expect(
      within(screen.getByLabelText("当前请求指标")).getByText("7.125 ms"),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: `查看 Attempt 2 · ${intervalLabel}` }),
    ).toBeTruthy();
    expect(view.onRequest).not.toHaveBeenCalled();
    const pages = view.fetch.mock.calls
      .map(([url]) => url)
      .filter((url) => url.pathname.endsWith("/requests"));
    expect(pages.map((url) => Object.fromEntries(url.searchParams))).toEqual([
      {
        trial: "trial",
        from: "100",
        to: "200",
        status: "succeeded",
        offset: "0",
        page_size: "6",
      },
      {
        trial: "trial",
        from: "100",
        to: "200",
        status: "succeeded",
        offset: "6",
        page_size: "6",
      },
    ]);
    expect(
      view.fetch.mock.calls.filter(([url]) =>
        url.pathname.endsWith("/timeline"),
      ),
    ).toHaveLength(1);
    fireEvent.click(
      screen.getByRole("button", { name: /Trial 1 \/ Session 2 \/ Turn 7/ }),
    );
    expect(view.onRequest).toHaveBeenCalledWith("turn-7");
  });

  it("resets pagination immediately when the request scope changes", async () => {
    const view = pane("trial=trial&from=100&to=200&status=succeeded");
    await screen.findByRole("button", { name: "下一页" });
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    await screen.findByRole("button", {
      name: /Trial 1 \/ Session 2 \/ Turn 7/,
    });
    view.rerenderQuery("trial=another&from=300&to=400&status=failed");
    await screen.findByRole("button", {
      name: /Trial 1 \/ Session 2 \/ Turn 1/,
    });
    const last = view.fetch.mock.calls.at(-1)![0];
    expect(Object.fromEntries(last.searchParams)).toEqual({
      trial: "another",
      from: "300",
      to: "400",
      status: "failed",
      offset: "0",
      page_size: "6",
    });
    expect(
      (screen.getByRole("button", { name: "上一页" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
    expect(view.fetch.mock.calls).toHaveLength(3);
    view.rerenderQuery("trial=trial&from=100&to=200&status=succeeded");
    await screen.findByRole("button", {
      name: /Trial 1 \/ Session 2 \/ Turn 1/,
    });
    expect(
      (screen.getByRole("button", { name: "上一页" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
  });

  it("keeps zero-duration evidence as text and draws positive intervals at their exact scale", async () => {
    pane("selected_turn=turn", "committed_turn_attempts", [
      {
        id: "zero",
        turn_id: "turn",
        attempt: 2,
        phase: "first_output_wait",
        label: "零时长区间",
        status: "succeeded",
        source: "client_observed",
        request: "请求",
        start: 1000,
        end: 1000,
        duration_ms: 0,
      },
      {
        id: "full",
        turn_id: "turn",
        attempt: 2,
        phase: "output_receive",
        label: "完整区间",
        status: "succeeded",
        source: "client_observed",
        request: "请求",
        start: 1000,
        end: 2000,
        duration_ms: 1000,
      },
      {
        id: "short",
        turn_id: "turn",
        attempt: 2,
        phase: "protocol_finish",
        label: "短区间",
        status: "succeeded",
        source: "client_observed",
        request: "请求",
        start: 1999,
        end: 2000,
        duration_ms: 1,
      },
    ]);
    const zero = (await screen.findByText("零时长区间")).closest(
      "[data-interval-id]",
    )!;
    expect(zero.textContent).toContain("0 ms");
    expect(zero.querySelector(".trace-waterfall-bar")).toBeNull();
    expect(zero.querySelector(".trace-waterfall-instant")).toBeTruthy();
    const full = screen
      .getByText("完整区间")
      .closest("[data-interval-id]")!
      .querySelector<HTMLElement>(".trace-waterfall-bar")!;
    const short = screen
      .getByText("短区间")
      .closest("[data-interval-id]")!
      .querySelector<HTMLElement>(".trace-waterfall-bar")!;
    expect(full.style.width).toBe("100%");
    expect(short.style.width).toBe("0.1%");
    expect(short.style.left).toBe("99.9%");
  });

  it("uses structured terminal intervals and sends complete evidence to existing diagnostics", async () => {
    const view = pane(
      "selected_turn=turn&trial=trial&from=100&to=200&timeline_page=2",
    );
    expect(
      await screen.findByRole("button", {
        name: `查看 Attempt 2 · ${intervalLabel}`,
      }),
    ).toBeTruthy();
    const url = view.fetch.mock.calls.find(([url]) =>
      url.pathname.endsWith("/timeline"),
    )![0];
    expect(Object.fromEntries(url.searchParams)).toEqual({
      trial: "trial",
      from: "100",
      to: "200",
      detail: "1",
      selected_turn: "turn",
      timeline_page: "2",
    });
    expect(screen.getByText("12 / 20")).toBeTruthy();
    expect(screen.getByText("输出细节已截断，事件覆盖不完整。")).toBeTruthy();
    expect(screen.getByText("Trace 导出已关闭")).toBeTruthy();
    fireEvent.click(
      screen.getByRole("button", { name: "查看完整执行记录与分页" }),
    );
    expect(view.onDiagnostic).toHaveBeenLastCalledWith(
      "/d/perf-run?var-selected_turn=turn&var-timeline_page=1",
    );
    expect(screen.queryByRole("button", { name: /查看请求 Trace/ })).toBeNull();
    expect(view.container.querySelector("iframe")).toBeNull();
    expect(view.fetch.mock.calls).toHaveLength(3);
  });

  it("offers the backend Trace link when export is enabled", async () => {
    const view = pane(
      "selected_turn=turn",
      "committed_turn_attempts",
      undefined,
      true,
    );
    fireEvent.click(
      await screen.findByRole("button", { name: /查看请求 Trace/ }),
    );
    expect(view.onDiagnostic).toHaveBeenLastCalledWith("/explore?trace=turn");
  });

  it.each([
    ["trace_disabled", "本次测试未开启 Trace，正式请求指标仍可查看。"],
    ["clock_not_observed", "未记录客户端时钟锚点，无法定位终态区间。"],
  ])("distinguishes %s from missing measurements", async (state, message) => {
    pane("selected_turn=turn", state);
    expect(await screen.findByText(message)).toBeTruthy();
    expect(screen.queryByRole("list", { name: "客户端终态区间" })).toBeNull();
  });

  it("removes cached timeline evidence when a refresh fails", async () => {
    const view = pane("selected_turn=turn");
    await screen.findByRole("button", {
      name: `查看 Attempt 2 · ${intervalLabel}`,
    });
    view.fail();
    await act(() =>
      view.client.refetchQueries({
        predicate: (query) => String(query.queryKey[1]).includes("/timeline?"),
      }),
    );
    await waitFor(() => expect(screen.getByRole("alert")).toBeTruthy());
    expect(
      screen.queryByRole("button", {
        name: `查看 Attempt 2 · ${intervalLabel}`,
      }),
    ).toBeNull();
    expect(screen.queryByRole("button", { name: /查看请求 Trace/ })).toBeNull();
    expect(screen.queryByLabelText("执行采集覆盖")).toBeNull();
  });
});
