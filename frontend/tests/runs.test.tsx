import { afterEach, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, useLocation } from "react-router-dom";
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
  return <output data-testid="location">{location.search}</output>;
}
function setup(query = "", duplicates = false, failHistory = false) {
  const fetch = vi.fn(async (url: URL) => {
    const active = url.searchParams.get("group") === "active";
    if (!active && failHistory)
      return new Response("unavailable", { status: 500 });
    const page = Number(url.searchParams.get("page"));
    const items = active
      ? [
          {
            id: "run-active",
            name: "当前负载",
            status: "running",
            start_ms: 1000,
            succeeded_turns: null,
          },
        ]
      : url.searchParams.get("search")
        ? []
        : page === 2
          ? [
              {
                id: "run-51",
                name: "第二页测试",
                status: "succeeded",
                start_ms: 1000,
                succeeded_turns: 0,
                failed_turns: 0,
                cancelled_turns: 0,
              },
            ]
          : [1, 2, 3, 4, 5].map((index) => ({
              id: `run-${index}`,
              name: "同名测试",
              status: "succeeded",
              start_ms: 1000,
              succeeded_turns: index * 10,
              failed_turns: 0,
              cancelled_turns: 0,
            }));
    return new Response(
      JSON.stringify({
        items,
        total: active ? 1 : 51,
        page,
        counts: { active: 1, history: 51, total: 52 },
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

it("keeps active tests above history with bounded reads and no fabricated progress", async () => {
  const fetch = setup();
  await screen.findByText("当前负载");
  await screen.findByRole("table", { name: "历史测试记录" });
  expect(
    screen.getByText("最终请求计数将在测试收尾后汇总。"),
  ).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "进入压测现场 →" })).toHaveAttribute(
    "href",
    "/runs/run-active",
  );
  expect(screen.getByRole("link", { name: "启动测试" })).toHaveAttribute(
    "href",
    "/control",
  );
  expect(
    within(screen.getByLabelText("测试数量")).getByText("52"),
  ).toBeInTheDocument();
  const urls = fetch.mock.calls.map(([url]) => url);
  expect(urls.every((url) => url.pathname === "/api/runs")).toBe(true);
  expect(
    urls
      .find((url) => url.searchParams.get("group") === "active")
      ?.searchParams.get("page_size"),
  ).toBe("6");
});

it("retains selected runs across pages and filtering, without querying each Run", async () => {
  const fetch = setup();
  fireEvent.click(
    await screen.findByRole("checkbox", { name: "选择 同名测试 (run-1)" }),
  );
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  fireEvent.click(
    await screen.findByRole("checkbox", { name: "选择 第二页测试 (run-51)" }),
  );
  const link = screen.getByRole("link", { name: "对比 2 个测试 →" });
  const target = new URL(link.getAttribute("href")!, "http://localhost");
  expect(target.searchParams.get("runs")).toBe("run-1,run-51");
  expect(target.searchParams.get("baseline")).toBe("run-1");
  expect(target.searchParams.get("candidate")).toBe("run-51");
  fireEvent.change(screen.getByPlaceholderText("测试名称或任务 ID"), {
    target: { value: "nothing" },
  });
  await screen.findByText(
    "暂无符合条件的历史结果。可调整筛选条件或等待测试结束。",
  );
  expect(
    screen.getByRole("link", { name: "对比 2 个测试 →" }),
  ).toBeInTheDocument();
  const params = new URLSearchParams(
    screen.getByTestId("location").textContent!,
  );
  expect(params.getAll("run")).toEqual(["run-1", "run-51"]);
  expect(params.has("page")).toBe(false);
  expect(
    fetch.mock.calls.every(
      ([url]) => url.pathname === "/api/runs" && !url.searchParams.has("run"),
    ),
  ).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "移除 run-1" }));
  expect(screen.getByRole("button", { name: "再选择一个测试" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "清空" }));
  expect(screen.queryByLabelText("已选测试")).not.toBeInTheDocument();
});

it("limits selection to four, distinguishes same-name Runs, and restores URL selection", async () => {
  setup("?run=run-1&run=run-2&run=run-3&run=run-4");
  expect(
    await screen.findByRole("checkbox", { name: "选择 同名测试 (run-1)" }),
  ).toBeChecked();
  expect(
    screen.getByRole("checkbox", { name: "选择 同名测试 (run-5)" }),
  ).toBeDisabled();
  const target = new URL(
    screen.getByRole("link", { name: "对比 4 个测试 →" }).getAttribute("href")!,
    "http://localhost",
  );
  expect(target.searchParams.get("runs")).toBe("run-1,run-2,run-3,run-4");
  fireEvent.click(screen.getByRole("button", { name: "移除 run-2" }));
  expect(
    screen.getByRole("checkbox", { name: "选择 同名测试 (run-5)" }),
  ).toBeEnabled();
});

it("reports duplicate IDs and corrupt files, and prevents ambiguous navigation or comparison", async () => {
  setup("?run=run-1&run=run-2", true);
  await screen.findByText(/发现重复的测试任务 ID/);
  expect(
    screen.getByRole("checkbox", { name: "选择 同名测试 (run-1)" }),
  ).toBeDisabled();
  expect(screen.getByRole("button", { name: "请移除重复 ID" })).toBeDisabled();
  expect(screen.getAllByText(/invalid.db（DatabaseError）/)).toHaveLength(1);
  expect(
    screen
      .getAllByRole("link")
      .some((link) => link.getAttribute("href")?.startsWith("/runs/run-1?")),
  ).toBe(false);
});

it("does not describe a failed history query as an empty history", async () => {
  setup("", false, true);
  await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
  expect(
    screen.queryByText(
      "暂无符合条件的历史结果。可调整筛选条件或等待测试结束。",
    ),
  ).not.toBeInTheDocument();
  expect(await screen.findByText("当前负载")).toBeInTheDocument();
});

it("explicitly trims duplicate and oversized URL selections", async () => {
  setup("?run=run-1&run=run-1&run=run-2&run=run-3&run=run-4&run=run-5");
  expect(
    await screen.findByText("选择列表已去重，最多保留前 4 个测试。"),
  ).toBeInTheDocument();
  expect(
    within(screen.getByLabelText("已选测试")).getAllByRole("button", {
      name: /^移除/,
    }),
  ).toHaveLength(4);
});
