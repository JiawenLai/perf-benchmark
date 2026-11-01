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
import {
  MemoryRouter,
  Route,
  Routes,
  useLocation,
  useNavigate,
} from "react-router-dom";
import Requests from "../src/pages/Requests";
import type { Row } from "../src/api";

const clients: QueryClient[] = [];
const originalScrollIntoView = Object.getOwnPropertyDescriptor(
  HTMLElement.prototype,
  "scrollIntoView",
);
const scrollIntoView = vi.fn();
const animationFrames = new Map<number, FrameRequestCallback>();
let frameId = 0;
function flushAnimationFrame() {
  act(() => {
    const callbacks = [...animationFrames.values()];
    animationFrames.clear();
    callbacks.forEach((callback) => callback(performance.now()));
  });
}
beforeEach(() => {
  scrollIntoView.mockClear();
  animationFrames.clear();
  frameId = 0;
  vi.stubGlobal(
    "requestAnimationFrame",
    vi.fn((callback: FrameRequestCallback) => {
      animationFrames.set(++frameId, callback);
      return frameId;
    }),
  );
  vi.stubGlobal(
    "cancelAnimationFrame",
    vi.fn((id: number) => animationFrames.delete(id)),
  );
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", {
    configurable: true,
    value: scrollIntoView,
  });
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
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

const request = (turn: string, extra: Row = {}): Row => ({
  turn_id: turn,
  request: `Trial 1 / Session 1 / Turn ${turn === "turn-a" ? 1 : 2}`,
  trial_id: "trial",
  session_id: "session",
  status: "succeeded",
  source_record: 7,
  input_tokens: 0,
  output_tokens: 3,
  cached_tokens: null,
  ttft: 0.05,
  ttft_unit: "s",
  tpot: 50,
  tpot_unit: "ms",
  e2e: 0.2,
  e2e_unit: "s",
  ...extra,
});

function Navigation() {
  const location = useLocation();
  const navigate = useNavigate();
  return (
    <>
      <output aria-label="页面地址">{location.search}</output>
      <button onClick={() => navigate(-1)}>浏览器后退</button>
      <button onClick={() => navigate(1)}>浏览器前进</button>
    </>
  );
}

function app(route = "/runs/run/requests", first: Row = {}) {
  const a = request("turn-a", first);
  const b = request("turn-b", {
    status: "cancelled",
    ttft: null,
    ttft_reason: "non_streaming_response",
    tpot: null,
    tpot_reason: "non_streaming_response",
    e2e: 0,
  });
  const fetch = vi.fn(async (url: URL) => {
    let payload: object = { items: [] };
    if (url.pathname === "/api/runs/run")
      payload = {
        items: [{ status: "succeeded", start_ms: 100, end_ms: 400 }],
      };
    if (url.pathname.endsWith("/trials"))
      payload = { items: [{ trial_id: "trial", name: "测试轮次一" }] };
    if (url.pathname.endsWith("/requests")) {
      const offset = Number(url.searchParams.get("offset"));
      payload = {
        items: offset >= 60 ? [] : offset ? [request("turn-page-two")] : [a, b],
        total: 60,
      };
    }
    if (url.pathname.endsWith("/turn")) {
      const turn = url.searchParams.get("turn_id")!;
      payload = {
        items: [turn === "turn-a" ? a : turn === "turn-b" ? b : request(turn)],
        metrics: [],
      };
    }
    if (url.pathname.endsWith("/attempts"))
      payload = {
        items: [
          {
            ...a,
            attempt: Number(url.searchParams.get("offset")) + 1,
            retry_wait_ms: null,
            retry_wait_state: "前一 Attempt 不在本页",
          },
        ],
        total: 60,
      };
    return new Response(JSON.stringify(payload));
  });
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  clients.push(client);
  const view = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[route]}>
        <Routes>
          <Route path="/runs/:runId/requests" element={<Requests />} />
        </Routes>
        <Navigation />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const calls = (operation: string) =>
    fetch.mock.calls
      .filter(([url]) => url.pathname.endsWith(`/${operation}`))
      .map(([url]) => url);
  return { ...view, fetch, client, calls };
}

describe("inline request details", () => {
  it("keeps advanced edits local and applies the complete scope once while retaining the selected request and return route", async () => {
    const view = app(
      "/runs/run/requests?selected_turn=turn-a&return_to=%2Fruns%3Fstatus%3Dfailed%26offset%3D50",
    );
    await screen.findByRole("region", { name: "请求详情 turn-a" });
    fireEvent.click(screen.getByText(/时间、标识与列表位置（高级）/));
    const before = view.calls("requests").length;
    fireEvent.change(screen.getByRole("textbox", { name: "开始时间" }), {
      target: { value: "100" },
    });
    fireEvent.change(screen.getByRole("textbox", { name: "结束时间" }), {
      target: { value: "200" },
    });
    fireEvent.change(screen.getByRole("textbox", { name: "会话 ID" }), {
      target: { value: "session-x" },
    });
    expect(view.calls("requests")).toHaveLength(before);
    expect(screen.getByLabelText("页面地址")).not.toHaveTextContent("from=");
    fireEvent.click(screen.getByRole("button", { name: "应用高级筛选" }));
    await waitFor(() =>
      expect(view.calls("requests")).toHaveLength(before + 1),
    );
    expect(
      Object.fromEntries(view.calls("requests").at(-1)!.searchParams),
    ).toMatchObject({
      from: "100",
      to: "200",
      session_id: "session-x",
      offset: "0",
    });
    expect(screen.getByLabelText("页面地址")).toHaveTextContent(
      "selected_turn=turn-a",
    );
    fireEvent.click(screen.getByText("任务信息", { exact: true }));
    expect(screen.getByRole("link", { name: "返回测试列表" })).toHaveAttribute(
      "href",
      "/runs?status=failed&offset=50",
    );
    expect(
      screen.getByRole("region", { name: "已应用的请求范围" }),
    ).toHaveTextContent("100 → 200");
  });

  it.each([
    ["-1", "200"],
    ["1.5", "200"],
    ["now", "200"],
    ["201", "200"],
    ["100", "tomorrow"],
    ["9007199254740992", "now"],
    ["", "99"],
    ["401", ""],
  ])(
    "rejects invalid advanced time range %s to %s without querying",
    async (from, to) => {
      const view = app();
      await screen.findByRole("table", { name: "请求" });
      fireEvent.click(screen.getByText(/时间、标识与列表位置（高级）/));
      const before = view.calls("requests").length;
      fireEvent.change(screen.getByRole("textbox", { name: "开始时间" }), {
        target: { value: from },
      });
      fireEvent.change(screen.getByRole("textbox", { name: "结束时间" }), {
        target: { value: to },
      });
      fireEvent.click(screen.getByRole("button", { name: "应用高级筛选" }));
      expect(screen.getByRole("alert")).toBeVisible();
      expect(view.calls("requests")).toHaveLength(before);
      expect(screen.getByLabelText("页面地址")).not.toHaveTextContent("from=");
    },
  );

  it("clears applied filters and pagination without closing selected details or losing return context", async () => {
    const view = app(
      "/runs/run/requests?trial=trial&status=failed&from=100&to=now&session_id=session-x&turn_id=turn-a&offset=50&selected_turn=turn-a&return_to=%2Fruns%3Fq%3Dabc",
    );
    await screen.findByRole("region", { name: "当前页外的所选请求" });
    fireEvent.click(screen.getByRole("button", { name: "清除筛选" }));
    await waitFor(() =>
      expect(
        Object.fromEntries(view.calls("requests").at(-1)!.searchParams),
      ).not.toHaveProperty("from"),
    );
    const search = new URLSearchParams(
      screen.getByLabelText("页面地址").textContent!,
    );
    expect(Object.fromEntries(search)).toMatchObject({
      selected_turn: "turn-a",
      return_to: "/runs?q=abc",
      offset: "0",
    });
    for (const key of [
      "trial",
      "status",
      "from",
      "to",
      "session_id",
      "turn_id",
    ])
      expect(search.has(key)).toBe(false);
  });

  it("restores applied advanced fields through browser history and recovers an empty page without closing the selection", async () => {
    const view = app(
      "/runs/run/requests?from=100&to=200&offset=100&selected_turn=turn-a",
    );
    await screen.findByRole("region", { name: "当前页外的所选请求" });
    fireEvent.click(screen.getByRole("button", { name: "回到第一页" }));
    await waitFor(() =>
      expect(view.calls("requests").at(-1)!.searchParams.get("offset")).toBe(
        "0",
      ),
    );
    expect(
      screen.getByRole("region", { name: "请求详情 turn-a" }),
    ).toBeVisible();
    fireEvent.click(screen.getByText(/时间、标识与列表位置（高级）/));
    fireEvent.change(screen.getByRole("textbox", { name: "开始时间" }), {
      target: { value: "150" },
    });
    fireEvent.click(screen.getByRole("button", { name: "应用高级筛选" }));
    await waitFor(() =>
      expect(view.calls("requests").at(-1)!.searchParams.get("from")).toBe(
        "150",
      ),
    );
    fireEvent.click(screen.getByRole("button", { name: "浏览器后退" }));
    await waitFor(() =>
      expect(screen.getByRole("textbox", { name: "开始时间" })).toHaveValue(
        "100",
      ),
    );
    expect(screen.getByRole("textbox", { name: "结束时间" })).toHaveValue(
      "200",
    );
    expect(screen.getByLabelText("页面地址")).toHaveTextContent(
      "selected_turn=turn-a",
    );
  });

  it("labels absent units and identity explicitly without guessing or rounding source identities", async () => {
    app("/runs/run/requests", {
      request: null,
      trial_id: null,
      ttft_unit: null,
      source_record: 123456789,
      input_tokens: 123456789,
    });
    const trigger = await screen.findByRole("button", {
      name: "展开请求详情 turn-a",
    });
    const row = trigger.closest("tr")!;
    expect(row).toHaveTextContent("turn-a");
    expect(row).toHaveTextContent("轮次未记录");
    expect(row).toHaveTextContent("0.05 单位未记录");
    fireEvent.click(trigger);
    const facts = await screen.findByLabelText("请求来源与用量");
    expect(facts).toHaveTextContent("来源记录123,456,789");
    expect(facts).toHaveTextContent("输入 Token123,456,789");
  });

  it("keeps one semantic summary per request and renders every measured value with its own unit", async () => {
    const view = app();
    const rows = await screen.findAllByTestId("request-summary-row");
    expect(screen.getAllByRole("table", { name: "请求" })).toHaveLength(1);
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("0.05 s");
    expect(rows[0]).toHaveTextContent("50 ms");
    expect(rows[0]).toHaveTextContent("0.2 s");
    expect(rows[1]).toHaveTextContent("0 s");
    expect(rows[1].querySelector('[data-metric="ttft"]')).toHaveTextContent(
      "不可用",
    );
    expect(rows[1].querySelector('[data-metric="ttft"]')).not.toHaveTextContent(
      "0 s",
    );
    expect(rows[1].querySelector('[data-metric="ttft"] small')).toHaveAttribute(
      "title",
      "non_streaming_response",
    );
    expect(view.calls("turn")).toHaveLength(0);
    expect(view.calls("attempts")).toHaveLength(0);
    expect(view.calls("server-evidence")).toHaveLength(0);
  });

  it("opens the selected detail immediately after its summary and fetches only the selected request", async () => {
    const view = app();
    const trigger = await screen.findByRole("button", {
      name: "展开请求详情 turn-a",
    });
    fireEvent.click(trigger);
    const region = await screen.findByRole("region", {
      name: "请求详情 turn-a",
    });
    const detailRow = region.closest("tr")!;
    expect(detailRow.previousElementSibling).toHaveAttribute(
      "data-turn-id",
      "turn-a",
    );
    expect(screen.getAllByTestId("request-detail-row")).toHaveLength(1);
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    expect(trigger).toHaveAttribute("aria-controls", region.id);
    await within(region).findByText("7");
    expect(within(region).getByLabelText("请求来源与用量")).toHaveTextContent(
      "输入 Token0",
    );
    expect(within(region).getByLabelText("请求来源与用量")).toHaveTextContent(
      "输出 Token3",
    );
    expect(within(region).getByLabelText("请求来源与用量")).toHaveTextContent(
      "缓存 Token未记录",
    );
    expect(
      view
        .calls("turn")
        .every((url) => url.searchParams.get("turn_id") === "turn-a"),
    ).toBe(true);
    expect(
      view
        .calls("attempts")
        .every((url) => url.searchParams.get("turn_id") === "turn-a"),
    ).toBe(true);
    expect(view.calls("server-evidence")).toHaveLength(0);
    await waitFor(() =>
      expect(
        within(region).getByRole("table", { name: "执行记录" }),
      ).toHaveTextContent("50 ms"),
    );

    fireEvent.click(
      await screen.findByRole("button", { name: "展开请求详情 turn-b" }),
    );
    await screen.findByRole("region", { name: "请求详情 turn-b" });
    expect(
      screen.queryByRole("region", { name: "请求详情 turn-a" }),
    ).toBeNull();
    expect(screen.getAllByTestId("request-detail-row")).toHaveLength(1);
  });

  it("returns focus on close and preserves the expanded region and focus when the page refreshes", async () => {
    const view = app();
    const trigger = await screen.findByRole("button", {
      name: "展开请求详情 turn-a",
    });
    expect(scrollIntoView).not.toHaveBeenCalled();
    trigger.focus();
    fireEvent.click(trigger);
    const region = await screen.findByRole("region", {
      name: "请求详情 turn-a",
    });
    const close = within(region).getByRole("button", { name: "关闭详情" });
    expect(scrollIntoView).not.toHaveBeenCalled();
    const cancellations = vi.mocked(cancelAnimationFrame).mock.calls.length;
    await act(async () => {
      view.client.setQueriesData<{ total: number }>(
        { predicate: (q) => String(q.queryKey[1]).includes("/requests?") },
        (page) => (page ? { ...page, total: 61 } : page),
      );
    });
    await waitFor(() =>
      expect(cancelAnimationFrame).toHaveBeenCalledTimes(cancellations + 1),
    );
    expect(animationFrames.size).toBe(1);
    flushAnimationFrame();
    expect(scrollIntoView).toHaveBeenCalledExactlyOnceWith({
      block: "nearest",
      behavior: "instant",
    });
    expect(scrollIntoView.mock.instances[0]).toBe(
      within(region).getByRole("heading", { name: "请求详情" }),
    );
    expect(trigger).toHaveFocus();
    close.focus();
    const before = view.calls("turn").length;
    await act(async () => {
      await view.client.refetchQueries({
        predicate: (q) => String(q.queryKey[1]).includes("/requests?"),
      });
    });
    flushAnimationFrame();
    expect(screen.getByRole("region", { name: "请求详情 turn-a" })).toBe(
      region,
    );
    expect(close).toHaveFocus();
    expect(view.calls("turn")).toHaveLength(before);
    expect(scrollIntoView).toHaveBeenCalledTimes(1);
    fireEvent.click(close);
    expect(
      screen.queryByRole("region", { name: "请求详情 turn-a" }),
    ).toBeNull();
    expect(trigger).toHaveFocus();
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(trigger);
    await screen.findByRole("region", { name: "请求详情 turn-a" });
    fireEvent.click(screen.getByRole("button", { name: "关闭详情" }));
    flushAnimationFrame();
    expect(scrollIntoView).toHaveBeenCalledTimes(1);
    fireEvent.click(trigger);
    await screen.findByRole("region", { name: "请求详情 turn-a" });
    flushAnimationFrame();
    expect(scrollIntoView).toHaveBeenCalledTimes(2);
  });

  it("reveals initial URL selection and browser history selections once while restoring the Attempt page", async () => {
    const view = app(
      "/runs/run/requests?selected_turn=turn-a&attempt_offset=50&from=100&to=200&status=failed",
    );
    await screen.findByRole("region", { name: "请求详情 turn-a" });
    await waitFor(() => expect(view.calls("attempts")).toHaveLength(1));
    flushAnimationFrame();
    expect(scrollIntoView).toHaveBeenCalledTimes(1);
    expect(view.calls("attempts")[0].searchParams.get("offset")).toBe("50");
    for (const url of [...view.calls("turn"), ...view.calls("attempts")]) {
      expect(url.searchParams.has("from")).toBe(false);
      expect(url.searchParams.has("to")).toBe(false);
      expect(url.searchParams.has("status")).toBe(false);
    }
    fireEvent.click(
      screen.getByRole("button", { name: "展开请求详情 turn-b" }),
    );
    await screen.findByRole("region", { name: "请求详情 turn-b" });
    flushAnimationFrame();
    expect(scrollIntoView).toHaveBeenCalledTimes(2);
    expect(screen.getByLabelText("页面地址")).toHaveTextContent(
      "attempt_offset=0",
    );
    fireEvent.click(screen.getByRole("button", { name: "浏览器后退" }));
    await screen.findByRole("region", { name: "请求详情 turn-a" });
    flushAnimationFrame();
    expect(scrollIntoView).toHaveBeenCalledTimes(3);
    expect(screen.getByLabelText("页面地址")).toHaveTextContent(
      "attempt_offset=50",
    );
    fireEvent.click(screen.getByRole("button", { name: "浏览器前进" }));
    await screen.findByRole("region", { name: "请求详情 turn-b" });
    flushAnimationFrame();
    expect(scrollIntoView).toHaveBeenCalledTimes(4);
    expect(screen.getByLabelText("页面地址")).toHaveTextContent(
      "attempt_offset=0",
    );
  });

  it("keeps off-page deep links discoverable and preserves selected_turn across pagination and filter changes", async () => {
    app("/runs/run/requests?selected_turn=turn-outside&attempt_offset=50");
    const outside = await screen.findByRole("region", {
      name: "当前页外的所选请求",
    });
    flushAnimationFrame();
    expect(scrollIntoView).toHaveBeenCalledTimes(1);
    expect(outside).toHaveTextContent("所选请求不在当前分页或筛选结果中");
    expect(
      within(outside).getByRole("region", { name: "请求详情 turn-outside" }),
    ).toBeTruthy();
    expect(screen.queryByTestId("request-detail-row")).toBeNull();
    fireEvent.click(
      within(
        screen.getByRole("navigation", { name: "请求列表分页" }),
      ).getByRole("button", { name: "下一页" }),
    );
    await screen.findByRole("button", { name: "展开请求详情 turn-page-two" });
    expect(screen.getByLabelText("页面地址")).toHaveTextContent(
      "selected_turn=turn-outside",
    );
    expect(screen.getByLabelText("页面地址")).toHaveTextContent("offset=50");
    fireEvent.change(screen.getByRole("combobox", { name: "状态" }), {
      target: { value: "cancelled" },
    });
    await screen.findByRole("button", { name: "展开请求详情 turn-a" });
    expect(screen.getByLabelText("页面地址")).toHaveTextContent(
      "selected_turn=turn-outside",
    );
    expect(
      new URLSearchParams(screen.getByLabelText("页面地址").textContent!).get(
        "offset",
      ),
    ).toBe("0");
    flushAnimationFrame();
    expect(scrollIntoView).toHaveBeenCalledTimes(1);
  });

  it("reuses cached selected request reads when moving it between the current page and the outside-page region", async () => {
    const view = app("/runs/run/requests?selected_turn=turn-a");
    await screen.findByLabelText("请求来源与用量");
    await waitFor(() => expect(view.calls("attempts")).toHaveLength(1));
    flushAnimationFrame();
    expect(scrollIntoView).toHaveBeenCalledTimes(1);
    const turnReads = view.calls("turn").length;
    const attemptReads = view.calls("attempts").length;
    fireEvent.click(
      within(
        screen.getByRole("navigation", { name: "请求列表分页" }),
      ).getByRole("button", { name: "下一页" }),
    );
    await screen.findByRole("button", { name: "展开请求详情 turn-page-two" });
    expect(
      screen.getByRole("region", { name: "当前页外的所选请求" }),
    ).toHaveTextContent("请求详情");
    expect(
      screen.getAllByRole("region", { name: "请求详情 turn-a" }),
    ).toHaveLength(1);
    fireEvent.click(
      within(
        screen.getByRole("navigation", { name: "请求列表分页" }),
      ).getByRole("button", { name: "上一页" }),
    );
    await screen.findByTestId("request-detail-row");
    expect(
      screen.queryByRole("region", { name: "当前页外的所选请求" }),
    ).toBeNull();
    expect(view.calls("turn")).toHaveLength(turnReads);
    expect(view.calls("attempts")).toHaveLength(attemptReads);
    flushAnimationFrame();
    expect(scrollIntoView).toHaveBeenCalledTimes(1);
  });

  it("revokes inline details when the shared detail scope expires", async () => {
    const view = app("/runs/run/requests?selected_turn=turn-a");
    await screen.findByRole("region", { name: "请求详情 turn-a" });
    await waitFor(() => expect(view.calls("attempts")).toHaveLength(1));
    view.fetch.mockImplementationOnce(
      async () => new Response('{"reason":"detail_expired"}', { status: 410 }),
    );
    fireEvent.click(screen.getByRole("button", { name: "刷新本页" }));
    await waitFor(() =>
      expect(
        screen.queryByRole("region", { name: "请求详情 turn-a" }),
      ).toBeNull(),
    );
    expect(screen.queryByTestId("request-detail-row")).toBeNull();
    expect(screen.getByRole("alert")).toHaveTextContent("detail_expired");
    expect(screen.queryByRole("table", { name: "执行记录" })).toBeNull();
    expect(screen.queryByRole("table", { name: "请求" })).toBeNull();
    expect(
      screen.queryByRole("navigation", { name: "请求列表分页" }),
    ).toBeNull();
  });

  it("retains committed requests and selected details when a refresh fails transiently", async () => {
    const view = app("/runs/run/requests?selected_turn=turn-a");
    await screen.findByRole("region", { name: "请求详情 turn-a" });
    await waitFor(() => expect(view.calls("attempts")).toHaveLength(1));
    const read = view.fetch.getMockImplementation()!;
    view.fetch.mockImplementation(async (url) =>
      url.pathname.endsWith("/requests")
        ? new Response('{"reason":"temporarily_busy"}', {
            status: 503,
            headers: { "Retry-After": "0" },
          })
        : read(url),
    );
    fireEvent.click(screen.getByRole("button", { name: "刷新本页" }));
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent("temporarily_busy"),
    );
    expect(screen.getByRole("table", { name: "请求" })).toBeVisible();
    expect(
      screen.getByRole("region", { name: "请求详情 turn-a" }),
    ).toBeVisible();
    expect(screen.getByRole("table", { name: "执行记录" })).toBeVisible();
  });
});
