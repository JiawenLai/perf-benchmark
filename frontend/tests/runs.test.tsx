import { afterEach, expect, it, vi } from "vitest";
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
import Runs from "../src/pages/Runs";

const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.forEach((client) => client.clear());
  clients.length = 0;
  vi.unstubAllGlobals();
});
function Location() {
  const location = useLocation();
  const navigate = useNavigate();
  return (
    <>
      <output data-testid="location">{location.search}</output>
      <button onClick={() => navigate(-1)}>历史后退</button>
      <button onClick={() => navigate(1)}>历史前进</button>
    </>
  );
}
function setup(query = "", duplicates = false, fail = false, empty = false) {
  const fetch = vi.fn(async (url: URL) => {
    if (fail) return new Response("unavailable", { status: 500 });
    const page = Number(url.searchParams.get("page"));
    const items =
      empty || url.searchParams.get("search")
        ? []
        : page === 2
          ? [
              {
                id: "run-51",
                name: "第二页任务",
                status: "succeeded",
                start_ms: 1000,
                succeeded_turns: 0,
                failed_turns: 0,
                cancelled_turns: 0,
              },
            ]
          : [
              {
                id: "run-active",
                name: "当前负载",
                status: "running",
                start_ms: 1000,
                succeeded_turns: null,
              },
              ...[1, 2, 3, 4, 5].map((index) => ({
                id: `run-${index}`,
                name: "同名任务",
                status:
                  index === 4
                    ? "failed"
                    : index === 5
                      ? "cancelled"
                      : "succeeded",
                start_ms: 1000,
                failure_reason: index === 4 ? "执行阶段失败" : null,
                partial_turn_counts: index === 5,
                succeeded_turns: index * 10,
                failed_turns: 0,
                cancelled_turns: 0,
              })),
            ];
    return new Response(
      JSON.stringify({
        items: url.searchParams.get("status")
          ? items.filter((row) => row.status === url.searchParams.get("status"))
          : items,
        total: empty || url.searchParams.get("search") ? 0 : 52,
        page,
        counts: empty
          ? { active: 0, history: 0, total: 0 }
          : { active: 1, history: 51, total: 52 },
        errors: duplicates
          ? [{ file: "invalid.db", error: "DatabaseError" }]
          : [],
        duplicate_run_ids: duplicates ? ["run-1"] : [],
      }),
    );
  });
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/runs" + query]}>
        <Runs />
        <Location />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return fetch;
}

it("only lists tasks with bounded paging, status facts and name navigation", async () => {
  const fetch = setup();
  const activeLink = await screen.findByRole("link", { name: "当前负载" });
  expect(activeLink).toHaveAttribute("href", "/runs/run-active");
  const table = screen.getByRole("table", { name: "测试任务列表" });
  expect(within(table).getAllByRole("columnheader")).toHaveLength(6);
  expect(screen.getAllByRole("link", { name: "同名任务" })[0]).toHaveAttribute(
    "href",
    "/runs/run-1/results",
  );
  expect(within(activeLink.closest("tr")!).getAllByText("—")).toHaveLength(3);
  const stopped = within(
    screen.getByText("已停止", { selector: ".state" }).closest("tr")!,
  );
  expect(stopped.getByText("部分结果")).toBeVisible();
  expect(stopped.getByText("50")).toBeVisible();
  expect(stopped.getAllByText("0")).toHaveLength(2);
  expect(
    within(screen.getByLabelText("测试数量")).getByText("52"),
  ).toBeInTheDocument();
  expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
  expect(
    screen.queryByRole("columnheader", { name: "对比" }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("link", { name: "开始测试" }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("link", { name: "对比结果" }),
  ).not.toBeInTheDocument();
  expect(
    fetch.mock.calls.every(
      ([url]) =>
        url.pathname === "/api/runs" &&
        !url.searchParams.has("group") &&
        url.searchParams.get("page_size") === "50",
    ),
  ).toBe(true);
});

it("exposes the failure reason on focus, hover and activation", async () => {
  setup();
  const badge = await screen.findByRole("button", {
    name: "失败，查看失败原因",
  });
  const popup = document.getElementById(badge.getAttribute("aria-controls")!)!;
  // jsdom does not implement the browser's popover top layer.
  const showPopover = vi.fn(() => {
    popup.style.display = "block";
  });
  const hidePopover = vi.fn(() => {
    popup.style.removeProperty("display");
  });
  Object.assign(popup, { showPopover, hidePopover });
  expect(screen.queryByRole("tooltip")).toBeNull();
  fireEvent.pointerEnter(badge, { pointerType: "mouse" });
  expect(showPopover).toHaveBeenCalledOnce();
  expect(screen.getByRole("tooltip")).toHaveTextContent("执行阶段失败");
  fireEvent.pointerLeave(badge, { pointerType: "mouse" });
  expect(hidePopover).toHaveBeenCalledOnce();
  expect(screen.queryByRole("tooltip")).toBeNull();
  fireEvent.focus(badge);
  expect(badge).toHaveAccessibleDescription("执行阶段失败");
  fireEvent.keyDown(badge, { key: "Escape" });
  expect(screen.queryByRole("tooltip")).toBeNull();
  fireEvent.click(badge);
  expect(screen.getByRole("tooltip")).toBeVisible();
  fireEvent.click(badge);
  expect(screen.queryByRole("tooltip")).toBeNull();
});

it("pages through the same list, applies status and resets page", async () => {
  const fetch = setup("?page=2");
  const second = await screen.findByRole("link", { name: "第二页任务" });
  expect(second).toHaveAttribute("href", "/runs/run-51/results");
  expect(within(second.closest("tr")!).getAllByText("0")).toHaveLength(3);
  fireEvent.change(screen.getByRole("combobox", { name: "状态" }), {
    target: { value: "running" },
  });
  await screen.findByRole("link", { name: "当前负载" });
  expect(
    screen.queryByRole("link", { name: "同名任务" }),
  ).not.toBeInTheDocument();
  expect(
    fetch.mock.calls.some(
      ([url]) =>
        url.searchParams.get("status") === "running" &&
        url.searchParams.get("page") === "1",
    ),
  ).toBe(true);
  expect(
    new URLSearchParams(screen.getByTestId("location").textContent!).has(
      "page",
    ),
  ).toBe(false);
});

it("offers clearing filters when a search has no matches", async () => {
  setup();
  await screen.findByRole("link", { name: "当前负载" });
  fireEvent.change(screen.getByPlaceholderText("任务名称或 ID"), {
    target: { value: "nothing" },
  });
  await screen.findByText("暂无符合条件的任务，可调整筛选条件。");
  expect(screen.getByRole("button", { name: "清除筛选" })).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "清除筛选" }));
  await screen.findByRole("link", { name: "当前负载" });
  expect(screen.getByTestId("location")).toHaveTextContent("");
});

it("reports duplicate IDs and corrupt files without opening an ambiguous task", async () => {
  setup("", true);
  await screen.findByText(/发现重复的测试任务 ID/);
  expect(screen.getAllByText(/invalid.db（DatabaseError）/)).toHaveLength(1);
  expect(
    screen
      .getAllByRole("link")
      .some((link) => link.getAttribute("href")?.startsWith("/runs/run-1/")),
  ).toBe(false);
  expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
});

it("shows a read error without implying the list is empty", async () => {
  setup("", false, true);
  await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
  expect(
    screen.queryByText("暂无符合条件的任务，可调整筛选条件。"),
  ).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "刷新" })).toBeEnabled();
});

it("restores status filtering through browser history", async () => {
  setup();
  await screen.findByRole("link", { name: "当前负载" });
  const status = screen.getByRole("combobox", { name: "状态" });
  fireEvent.change(status, { target: { value: "running" } });
  await screen.findByRole("link", { name: "当前负载" });
  fireEvent.change(status, { target: { value: "failed" } });
  await screen.findByRole("link", { name: "同名任务" });
  fireEvent.click(screen.getByRole("button", { name: "历史后退" }));
  await screen.findByRole("link", { name: "当前负载" });
  expect(status).toHaveValue("running");
  fireEvent.click(screen.getByRole("button", { name: "历史前进" }));
  await screen.findByRole("link", { name: "同名任务" });
  expect(status).toHaveValue("failed");
});

it("keeps a cleared search when status changes before navigation renders", async () => {
  setup("?search=nothing&page=2");
  await screen.findByText("暂无符合条件的任务，可调整筛选条件。");
  const search = screen.getByPlaceholderText("任务名称或 ID");
  const status = screen.getByRole("combobox", { name: "状态" });

  act(() => {
    fireEvent.change(search, { target: { value: "" } });
    fireEvent.change(status, { target: { value: "running" } });
  });

  await screen.findByRole("link", { name: "当前负载" });
  expect(search).toHaveValue("");
  expect(status).toHaveValue("running");
  expect(screen.getByTestId("location")).toHaveTextContent("?status=running");
  expect(screen.getByTestId("location")).not.toHaveTextContent("page=");

  fireEvent.click(screen.getByRole("button", { name: "历史后退" }));
  await waitFor(() => expect(status).toHaveValue(""));
  expect(search).toHaveValue("");
  fireEvent.click(screen.getByRole("button", { name: "历史后退" }));
  expect(search).toHaveValue("");
  expect(screen.getByTestId("location").textContent).toBe("");
  fireEvent.click(screen.getByRole("button", { name: "历史前进" }));
  await waitFor(() => expect(status).toHaveValue("running"));
  await screen.findByRole("link", { name: "当前负载" });

  fireEvent.click(screen.getByRole("button", { name: "历史后退" }));
  await waitFor(() => expect(status).toHaveValue(""));
  fireEvent.change(search, { target: { value: "nothing" } });
  await screen.findByText("暂无符合条件的任务，可调整筛选条件。");
  expect(screen.getByTestId("location")).toHaveTextContent("?search=nothing");
  expect(screen.getByTestId("location")).not.toHaveTextContent("status=");
});

it("does not restore removed comparison UI from obsolete selection parameters", async () => {
  setup("?run=run-1&run=run-2");
  await screen.findByRole("link", { name: "当前负载" });
  expect(screen.queryByLabelText("已选测试")).not.toBeInTheDocument();
  expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
  expect(
    screen.queryByRole("link", { name: "对比结果" }),
  ).not.toBeInTheDocument();
});

it("replaces successive search edits while keeping status history and list context", async () => {
  setup("?page=2");
  await screen.findByRole("link", { name: "第二页任务" });
  fireEvent.change(screen.getByRole("combobox", { name: "状态" }), {
    target: { value: "running" },
  });
  const active = await screen.findByRole("link", { name: "当前负载" });
  expect(active).toHaveAttribute("href", "/runs/run-active");
  for (const value of ["n", "no", "nothing"])
    fireEvent.change(screen.getByPlaceholderText("任务名称或 ID"), {
      target: { value },
    });
  await screen.findByText("暂无符合条件的任务，可调整筛选条件。");
  fireEvent.click(screen.getByRole("button", { name: "历史后退" }));
  await screen.findByRole("link", { name: "第二页任务" });
  expect(screen.getByPlaceholderText("任务名称或 ID")).toHaveValue("");
  expect(screen.getByTestId("location")).toHaveTextContent("?page=2");
});

it("guides the first test through the home page when there are no tasks", async () => {
  setup("", false, false, true);
  const empty = await screen.findByRole("status", { name: "暂无测试任务" });
  expect(empty).toHaveTextContent(
    "返回首页，进入“开始测试”选择场景并启动测试。",
  );
  expect(within(empty).queryByRole("link")).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "清除筛选" }),
  ).not.toBeInTheDocument();
});
