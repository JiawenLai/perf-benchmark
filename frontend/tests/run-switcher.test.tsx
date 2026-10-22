import { afterEach, describe, expect, it, vi } from "vitest";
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
  useParams,
} from "react-router-dom";
import RunSwitcher from "../src/RunSwitcher";
import RunPicker from "../src/RunPicker";
import Run from "../src/pages/Run";

vi.mock("../src/Plot", () => ({ default: () => <div /> }));
vi.mock("../src/ResultDashboard", () => ({ default: () => <div /> }));

const clients: QueryClient[] = [];
const visitsKey = "workbench.run-views";
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

const runs = [
  { id: "run-a", name: "同名测试", status: "succeeded" },
  { id: "run-b", name: "同名测试", status: "running" },
];

function mockDirectory() {
  const calls: URL[] = [];
  const fetch = vi.fn(async (input: URL) => {
    calls.push(input);
    const data =
      input.pathname === "/api/runs"
        ? { items: runs, total: 102 }
        : input.pathname === "/api/runs/run-a"
          ? { items: [{ ...runs[0], start_ms: 0 }] }
          : { items: [] };
    return new Response(JSON.stringify(data));
  });
  vi.stubGlobal("fetch", fetch);
  return calls;
}

function RouteContent({ full }: { full: boolean }) {
  const location = useLocation();
  const navigate = useNavigate();
  const id = useParams().runId!;
  return (
    <>
      {full ? (
        <Run key={location.pathname} />
      ) : (
        <RunSwitcher key={location.pathname} id={id} name="同名测试" />
      )}
      <output aria-label="当前位置">
        {location.pathname + location.search}
      </output>
      <button
        onClick={() =>
          navigate(`${location.pathname}?panel=results&trial=${id}%3Atrial-3`)
        }
      >
        修改当前任务视图
      </button>
    </>
  );
}

function app(route = "/runs/run-a", full = false) {
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false, staleTime: Infinity, gcTime: Infinity },
    },
  });
  clients.push(client);
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[route]}>
        <Routes>
          <Route path="/runs/:runId" element={<RouteContent full={full} />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return client;
}

async function choose(id: string) {
  fireEvent.click(screen.getByRole("button", { name: "切换测试任务" }));
  const list = await screen.findByRole("list", { name: "可选测试任务" });
  fireEvent.click(within(list).getByRole("button", { name: new RegExp(id) }));
}

describe("Run switching", () => {
  it("disables ambiguous Run IDs while keeping other records selectable without duplicate keys", async () => {
    const consoleError = vi
      .spyOn(console, "error")
      .mockImplementation(() => {});
    const onSelect = vi.fn();
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(
            JSON.stringify({
              items: [
                { id: "duplicate", name: "结果目录一", status: "succeeded" },
                { id: "duplicate", name: "结果目录二", status: "failed" },
                runs[1],
              ],
              total: 3,
              duplicate_run_ids: ["duplicate"],
            }),
          ),
      ),
    );
    const client = new QueryClient();
    clients.push(client);
    render(
      <QueryClientProvider client={client}>
        <RunPicker onSelect={onSelect} />
      </QueryClientProvider>,
    );
    const list = await screen.findByRole("list", { name: "可选测试任务" });
    expect(screen.getByRole("alert")).toHaveTextContent("冲突记录已禁用");
    const conflicts = within(list).getAllByRole("button", {
      name: /duplicate/,
    });
    expect(conflicts).toHaveLength(2);
    for (const button of conflicts) {
      expect(button).toBeDisabled();
      fireEvent.click(button);
    }
    expect(onSelect).not.toHaveBeenCalled();
    fireEvent.keyDown(screen.getByRole("searchbox"), { key: "ArrowDown" });
    const normal = within(list).getByRole("button", { name: /run-b/ });
    expect(normal).toHaveFocus();
    fireEvent.click(normal);
    expect(onSelect).toHaveBeenCalledExactlyOnceWith(runs[1]);
    expect(consoleError).not.toHaveBeenCalled();
  });

  it("aborts an unfinished directory read when its chooser closes", async () => {
    let requestSignal: AbortSignal | null | undefined;
    vi.stubGlobal(
      "fetch",
      vi.fn((_input: URL, init: RequestInit) => {
        requestSignal = init.signal;
        return new Promise<Response>((_resolve, reject) => {
          requestSignal?.addEventListener("abort", () =>
            reject(new DOMException("Aborted", "AbortError")),
          );
        });
      }),
    );
    app();
    fireEvent.click(screen.getByRole("button", { name: "切换测试任务" }));
    await waitFor(() => expect(requestSignal).toBeDefined());
    fireEvent.click(screen.getByRole("button", { name: "关闭任务切换器" }));
    await waitFor(() => expect(requestSignal?.aborted).toBe(true));
  });

  it("integrates into the workbench and reads a directory only while open, without joining Run polling", async () => {
    vi.stubGlobal(
      "IntersectionObserver",
      class {
        observe() {}
        disconnect() {}
      },
    );
    const calls = mockDirectory();
    const client = app("/runs/run-a?panel=results", true);
    await screen.findByRole("heading", { name: "同名测试" });
    expect(calls.filter((url) => url.pathname === "/api/runs")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "切换测试任务" }));
    await screen.findByRole("list", { name: "可选测试任务" });
    expect(calls.filter((url) => url.pathname === "/api/runs")).toHaveLength(1);
    await act(async () => {
      await client.refetchQueries({
        predicate: (query) => query.queryKey[0] === "api",
      });
    });
    expect(calls.filter((url) => url.pathname === "/api/runs")).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "关闭任务切换器" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "切换测试任务" })).toHaveFocus();
    await waitFor(() => {
      expect(
        client.getQueryCache().findAll({ queryKey: ["run-picker"] }),
      ).toHaveLength(0);
    });
  });

  it("starts a new Run with a clean query and restores each Run's own exact URL state", async () => {
    mockDirectory();
    const query =
      "?panel=diagnostic&view=distribution&trial=run-a%3Atrial-2&statistics=am%2Cp99&window=steady&selected_turn=run-a%3Aturn-1&from=10&to=20";
    app("/runs/run-a" + query);
    await choose("run-b");
    expect(screen.getByLabelText("当前位置")).toHaveTextContent(
      /^\/runs\/run-b$/,
    );
    fireEvent.click(screen.getByRole("button", { name: "修改当前任务视图" }));
    await choose("run-a");
    expect(screen.getByLabelText("当前位置").textContent).toBe(
      "/runs/run-a" + query,
    );
    await choose("run-b");
    expect(screen.getByLabelText("当前位置").textContent).toBe(
      "/runs/run-b?panel=results&trial=run-b%3Atrial-3",
    );
  });

  it("treats a directly opened URL as authoritative over a saved view", async () => {
    mockDirectory();
    sessionStorage.setItem(
      visitsKey,
      JSON.stringify([{ id: "run-a", query: "?trial=old" }]),
    );
    app("/runs/run-a?panel=results");
    await choose("run-b");
    await choose("run-a");
    expect(screen.getByLabelText("当前位置").textContent).toBe(
      "/runs/run-a?panel=results",
    );
  });

  it.each(["corrupt", "disabled"])(
    "keeps navigation usable when storage is %s",
    async (mode) => {
      mockDirectory();
      if (mode === "corrupt") sessionStorage.setItem(visitsKey, "{broken");
      else {
        vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
          throw new Error("disabled");
        });
        vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
          throw new Error("disabled");
        });
      }
      app("/runs/run-a?trial=run-a%3Atrial-2");
      await choose("run-b");
      expect(screen.getByLabelText("当前位置").textContent).toBe("/runs/run-b");
    },
  );

  it("retains at most twenty recently visited Run views", () => {
    mockDirectory();
    sessionStorage.setItem(
      visitsKey,
      JSON.stringify(
        Array.from({ length: 24 }, (_, i) => ({
          id: `run-${i}`,
          query: `?trial=${i}`,
        })),
      ),
    );
    app();
    const saved = JSON.parse(sessionStorage.getItem(visitsKey)!);
    expect(saved).toHaveLength(20);
    expect(saved[0].id).toBe("run-5");
    expect(saved.at(-1)).toEqual({ id: "run-a", query: "" });
  });

  it("supports keyboard selection, skips the current Run, and returns focus on Escape", async () => {
    mockDirectory();
    app();
    const trigger = screen.getByRole("button", { name: "切换测试任务" });
    fireEvent.click(trigger);
    const input = screen.getByRole("searchbox", { name: "查找测试任务" });
    expect(input).toHaveFocus();
    const list = await screen.findByRole("list", { name: "可选测试任务" });
    expect(within(list).getByRole("button", { name: /run-a/ })).toBeDisabled();
    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(within(list).getByRole("button", { name: /run-b/ })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it("paginates at fifty records, resets the page on a debounced search, and never loads per-Run details", async () => {
    const calls = mockDirectory();
    app();
    fireEvent.click(screen.getByRole("button", { name: "切换测试任务" }));
    await screen.findByRole("list", { name: "可选测试任务" });
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    await waitFor(() =>
      expect(calls.at(-1)?.searchParams.get("page")).toBe("2"),
    );
    fireEvent.change(screen.getByRole("searchbox"), {
      target: { value: "same name" },
    });
    await waitFor(() =>
      expect(calls.at(-1)?.searchParams.get("search")).toBe("same name"),
    );
    expect(calls.at(-1)?.searchParams.get("page")).toBe("1");
    expect(calls.every((url) => url.pathname === "/api/runs")).toBe(true);
    expect(calls).toHaveLength(3);
  });

  it("exposes errors, retry, and an empty state through the shared picker", async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(new Response("broken", { status: 500 }))
      .mockResolvedValue(new Response(JSON.stringify({ items: [], total: 0 })));
    vi.stubGlobal("fetch", fetch);
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    clients.push(client);
    render(
      <QueryClientProvider client={client}>
        <RunPicker onSelect={vi.fn()} />
      </QueryClientProvider>,
    );
    await screen.findByRole("alert");
    fireEvent.click(screen.getByRole("button", { name: "重新加载" }));
    await screen.findByText("没有匹配的测试，请调整名称或 ID。");
    expect(fetch).toHaveBeenCalledTimes(2);
  });
});
