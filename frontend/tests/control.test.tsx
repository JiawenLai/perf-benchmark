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
import { HashRouter } from "react-router-dom";
import Control from "../src/pages/Control";
import ControlPreview from "../src/ControlPreview";
import type { Settings } from "../src/api";
import { notify } from "../src/operation-feedback";

vi.mock("../src/operation-feedback", () => ({
  notify: {
    loading: vi.fn(
      (_title: string, options?: { id?: string | number }) =>
        options?.id ?? "control-operation",
    ),
    success: vi.fn(),
    error: vi.fn(),
    info: vi.fn(),
    dismiss: vi.fn(),
  },
}));

const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.forEach((client) => client.clear());
  clients.length = 0;
  vi.unstubAllGlobals();
  window.location.hash = "";
  vi.clearAllMocks();
});

it("labels cache warmup settings in the launch preview", () => {
  render(
    <ControlPreview
      summary={{
        config: "run.yaml",
        items: [
          { field: "cache_warmup_source", value: "token_prefix" },
          { field: "cache_warmup_tokens", value: 128 },
          { field: "cache_warmup_max_requests", value: 50 },
          { field: "cache_warmup_repeats", value: 2 },
          { field: "cache_warmup_concurrency", value: 3 },
          { field: "cache_warmup_request_limit", value: 100 },
        ],
      }}
    />,
  );
  expect(screen.getByText("缓存预热来源")).toBeVisible();
  expect(screen.getByText("精确 token 前缀")).toBeVisible();
  expect(screen.getByText("预热前缀 token 数")).toBeVisible();
  expect(screen.getByText("不同前缀请求上限")).toBeVisible();
  expect(screen.getByText("预热总请求上限")).toBeVisible();
  expect(screen.getByText("每输入重复次数")).toBeVisible();
  expect(screen.getByText("预热并发上限")).toBeVisible();
});

function renderControl(
  settings?: Settings,
  reply?: (
    url: URL,
    init?: RequestInit,
  ) => Response | Promise<Response> | undefined,
  sharedClient?: QueryClient,
) {
  const fetch = vi.fn(async (url: URL, init?: RequestInit) => {
    const response = reply?.(url, init);
    if (response) return response;
    const json = (body: unknown) =>
      new Response(JSON.stringify(body), {
        headers: { "Content-Type": "application/json" },
      });
    if (String(url).endsWith("/api/control/configs")) {
      return json({ configs: ["nested/run.yaml"] });
    }
    if (url.pathname === "/api/control/config") {
      return json({
        config: url.searchParams.get("name"),
        items: [{ field: "model", value: "preview-model" }],
      });
    }
    if (String(url).endsWith("/api/control/start")) {
      return json({ id: "run-new" });
    }
    if (String(url).endsWith("/api/control/cancel")) {
      return json({ cancel_requested: true });
    }
    return json({
      total: 2,
      page: 1,
      page_size: 10,
      jobs: [
        {
          id: "run-1",
          config: "nested/run.yaml",
          status: "running",
          can_cancel: true,
          process_state: "running",
          run_id: "run-1",
        },
        {
          id: "run-2",
          config: "done.yaml",
          status: "succeeded",
          can_cancel: false,
          process_state: "exited",
          run_id: "run-2",
          exit_code: 0,
        },
      ],
    });
  });
  vi.stubGlobal("fetch", fetch);
  const client =
    sharedClient ??
    new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
  clients.push(client);
  render(
    <QueryClientProvider client={client}>
      <HashRouter>
        <Control settings={settings} />
      </HashRouter>
    </QueryClientProvider>,
  );
  return fetch;
}

it("shows read-only copy and does not call the control API without config-root", async () => {
  const fetch = renderControl({
    control_enabled: false,
    grafana_url: null,
  });
  expect(
    screen.getByRole("heading", { name: "当前为只读查看" }),
  ).toBeInTheDocument();
  expect(screen.getByText(/无法在此启动或停止测试/)).toBeInTheDocument();
  expect(
    screen.getByText(/联系管理员添加测试配置并开放启动功能/),
  ).toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "启动测试" }),
  ).not.toBeInTheDocument();
  expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
  expect(screen.queryByLabelText("场景 YAML")).not.toBeInTheDocument();
  expect(screen.queryByText(/关闭网页仍会继续运行/)).not.toBeInTheDocument();
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 20));
  });
  expect(fetch).not.toHaveBeenCalled();
});

it("hides start while workbench settings are still unknown", () => {
  renderControl(undefined);
  expect(
    screen.getByRole("heading", { name: "当前为只读查看" }),
  ).toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "启动测试" }),
  ).not.toBeInTheDocument();
});

it("posts the selected YAML and links both starting and finished tasks by ID", async () => {
  const fetch = renderControl({
    control_enabled: true,
    grafana_url: null,
  });
  expect(screen.getByText(/关闭网页仍会继续运行/)).toBeInTheDocument();
  await screen.findByRole("option", { name: "nested/run.yaml" });

  const tasks = screen.getAllByRole("link", { name: "查看任务" });
  expect(tasks.map((task) => task.getAttribute("href"))).toEqual([
    "#/runs/run-1",
    "#/runs/run-2",
  ]);
  fireEvent.click(screen.getByRole("button", { name: "停止测试" }));
  expect(
    fetch.mock.calls.filter(([url]) =>
      String(url).endsWith("/api/control/cancel"),
    ),
  ).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: "确认停止" }));
  await waitFor(() =>
    expect(posted(fetch, "/api/control/cancel")).toEqual({ id: "run-1" }),
  );
  fireEvent.change(screen.getByRole("combobox", { name: "测试配置" }), {
    target: { value: "nested/run.yaml" },
  });
  await screen.findByText("preview-model");
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "启动测试" })).toBeEnabled(),
  );
  fireEvent.click(screen.getByRole("button", { name: "启动测试" }));
  await waitFor(() =>
    expect(notify.success).toHaveBeenCalledWith(
      "启动请求已受理",
      expect.objectContaining({
        id: vi.mocked(notify.loading).mock.results[1]?.value,
      }),
    ),
  );
  expect(posted(fetch, "/api/control/start")).toEqual({
    config: "nested/run.yaml",
  });
});

it("starts a preset with edited target and load fields", async () => {
  const fields = {
    "/pipeline/executor/settings/base_url": {
      required: true,
      kind: "STR",
      hint: "填写 URL",
    },
    "/pipeline/executor/settings/model": {
      required: true,
      kind: "STR",
      hint: "模型 ID",
    },
    "/pipeline/scheduler/settings/sweep/values": {
      required: true,
      kind: "INT[]",
      hint: "例如 1,2,4",
    },
    "/pipeline/executor/settings/stream": {
      required: true,
      kind: "BOOL",
      hint: "请选择",
    },
    "/pipeline/executor/settings/api_key": {
      required: false,
      kind: "STR",
      hint: "可留空",
    },
  };
  const fetch = renderControl(
    { control_enabled: true, grafana_url: null },
    (url) => {
      if (url.pathname === "/api/control/config")
        return Response.json({
          config: "nested/run.yaml",
          items: [],
          fields,
        });
    },
  );
  await screen.findByRole("option", { name: "nested/run.yaml" });
  fireEvent.change(screen.getByRole("combobox", { name: "测试配置" }), {
    target: { value: "nested/run.yaml" },
  });
  fireEvent.change(await screen.findByLabelText("服务地址"), {
    target: { value: "http://llm:8000" },
  });
  fireEvent.change(screen.getByLabelText("模型名称"), {
    target: { value: "my-model" },
  });
  fireEvent.change(screen.getByLabelText("并发档位"), {
    target: { value: "2,4,8" },
  });
  fireEvent.change(screen.getByLabelText("流式响应"), {
    target: { value: "false" },
  });
  expect(screen.getByLabelText("API Key")).not.toBeRequired();
  expect(screen.getByLabelText("模型名称")).toBeRequired();
  for (const [label, invalid, valid] of [
    ["模型名称", "  ", "my-model"],
    ["服务地址", "ftp://inference", "http://llm:8000"],
    ["并发档位", "1,1", "2,4,8"],
    ["并发档位", "1,0", "2,4,8"],
    ["API Key", "<| PAD |>", ""],
    ["模型名称", "test-<| STR? |>", "my-model"],
  ]) {
    const input = screen.getByLabelText(label);
    fireEvent.change(input, { target: { value: invalid } });
    fireEvent.click(screen.getByRole("button", { name: "启动测试" }));
    expect(input).toBeInvalid();
    expect(
      fetch.mock.calls.some(([url]) =>
        String(url).endsWith("/api/control/start"),
      ),
    ).toBe(false);
    fireEvent.change(input, { target: { value: valid } });
  }
  fireEvent.click(screen.getByRole("button", { name: "启动测试" }));
  await waitFor(() =>
    expect(posted(fetch, "/api/control/start")).toEqual({
      config: "nested/run.yaml",
      parameters: {
        "/pipeline/executor/settings/base_url": "http://llm:8000",
        "/pipeline/executor/settings/model": "my-model",
        "/pipeline/scheduler/settings/sweep/values": [2, 4, 8],
        "/pipeline/executor/settings/stream": false,
      },
    }),
  );
});

it("guides scenario management through home and restores configuration from navigation", async () => {
  renderControl({ control_enabled: true, grafana_url: null });
  expect(
    screen.queryByRole("link", { name: "管理场景" }),
  ).not.toBeInTheDocument();
  expect(screen.getByText(/需要管理场景时，返回首页/)).toBeInTheDocument();
  await screen.findByRole("option", { name: "nested/run.yaml" });
  fireEvent.change(screen.getByRole("combobox", { name: "测试配置" }), {
    target: { value: "nested/run.yaml" },
  });
  await waitFor(() =>
    expect(window.location.hash).toContain("config=nested%2Frun.yaml"),
  );
  await act(async () => {
    window.history.pushState(null, "", "#/control");
    window.dispatchEvent(new PopStateEvent("popstate"));
  });
  expect(screen.getByRole("combobox", { name: "测试配置" })).toHaveValue("");
  expect(screen.queryByText("preview-model")).not.toBeInTheDocument();
});

it("links an active task owned by another service without offering cancellation", async () => {
  renderControl({ control_enabled: true, grafana_url: null }, (url) => {
    if (url.pathname === "/api/control/jobs")
      return Response.json({
        total: 1,
        page: 1,
        page_size: 10,
        jobs: [
          {
            id: "run-remote",
            run_id: "run-remote",
            name: "另一服务的任务",
            config: "run.yaml",
            status: "running",

            process_state: "running",
            can_cancel: false,
          },
        ],
      });
  });
  expect(await screen.findByRole("link", { name: "查看任务" })).toHaveAttribute(
    "href",
    "#/runs/run-remote",
  );
  expect(
    screen.queryByRole("button", { name: "停止测试" }),
  ).not.toBeInTheDocument();
});

it("pages through launch history and filters the full history from the first page", async () => {
  const jobs = Array.from({ length: 12 }, (_, i) => ({
    id: `web-${i + 1}`,
    name: `测试 #${i + 1}`,
    config: "run.yaml",
    status: i === 11 ? "failed" : "succeeded",
    failure_reason: i === 11 ? "模型服务拒绝连接" : null,
    process_state: "exited",
    can_cancel: false,
  }));
  const fetch = renderControl(
    { control_enabled: true, grafana_url: null },
    (url) => {
      if (url.pathname !== "/api/control/jobs") return;
      const page = Number(url.searchParams.get("page"));
      const size = Number(url.searchParams.get("page_size"));
      const status = url.searchParams.get("status");
      const filtered = jobs.filter((job) => !status || job.status === status);
      return Response.json({
        jobs: filtered.slice((page - 1) * size, page * size),
        total: filtered.length,
        page,
        page_size: size,
      });
    },
  );
  await screen.findByText("测试 #1");
  expect(screen.getByText("12 项记录")).toBeVisible();
  expect(screen.getAllByRole("link", { name: "查看任务" })).toHaveLength(10);
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  const last = await screen.findByText("测试 #12");
  expect(screen.getAllByRole("link", { name: "查看任务" })).toHaveLength(2);
  expect(
    within(last.closest("li")!).getByRole("button", {
      name: "失败，查看失败原因",
    }),
  ).toBeVisible();
  const status = screen.getByRole("combobox", { name: "状态" });
  fireEvent.change(status, { target: { value: "failed" } });
  await screen.findByText("1 项记录");
  expect(screen.getAllByRole("link", { name: "查看任务" })).toHaveLength(1);
  expect(
    fetch.mock.calls.some(
      ([url]) =>
        url.searchParams.get("status") === "failed" &&
        url.searchParams.get("page") === "1",
    ),
  ).toBe(true);
  fireEvent.change(status, { target: { value: "running" } });
  await screen.findByText("没有符合该状态的测试。");
  fireEvent.click(screen.getByRole("button", { name: "清除筛选" }));
  expect(await screen.findByText("测试 #1")).toBeVisible();
});

it("allows Escape to keep the identified test running before one explicit cancellation", async () => {
  const fetch = renderControl({ control_enabled: true, grafana_url: null });
  const cancel = await screen.findByRole("button", { name: "停止测试" });
  fireEvent.click(cancel);
  const confirmation = screen.getByRole("group", {
    name: "停止 nested/run.yaml",
  });
  expect(confirmation).toHaveTextContent("已写入的结果仍可查看");
  fireEvent.keyDown(screen.getByRole("button", { name: "确认停止" }), {
    key: "Escape",
  });
  expect(
    screen.queryByRole("button", { name: "确认停止" }),
  ).not.toBeInTheDocument();
  expect(cancel).toHaveFocus();
  expect(
    fetch.mock.calls.filter(([url]) =>
      String(url).endsWith("/api/control/cancel"),
    ),
  ).toHaveLength(0);
  expect(notify.loading).not.toHaveBeenCalled();
  fireEvent.click(cancel);
  fireEvent.click(screen.getByRole("button", { name: "继续运行" }));
  expect(cancel).toHaveFocus();
  expect(notify.loading).not.toHaveBeenCalled();
  fireEvent.click(cancel);
  fireEvent.click(screen.getByRole("button", { name: "确认停止" }));
  await waitFor(() =>
    expect(notify.success).toHaveBeenCalledWith(
      "任务已停止",
      expect.objectContaining({
        id: vi.mocked(notify.loading).mock.results[0]?.value,
      }),
    ),
  );
  await waitFor(() => expect(cancel).toHaveFocus());
  expect(
    fetch.mock.calls.filter(([url]) =>
      String(url).endsWith("/api/control/cancel"),
    ),
  ).toHaveLength(1);
  expect(screen.getAllByRole("link", { name: "查看任务" })[1]).toHaveAttribute(
    "href",
    "#/runs/run-2",
  );
});

it("shows the server reason and does not claim success when start is refused", async () => {
  const fetch = vi.fn(async (url: URL) => {
    const path = String(url);
    const json = (body: unknown, status = 200) =>
      new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json" },
      });
    if (path.endsWith("/api/control/configs"))
      return json({ configs: ["run.yaml"] });
    if (url.pathname === "/api/control/config")
      return json({
        config: "run.yaml",
        items: [{ field: "model", value: "preview-model" }],
      });
    if (url.pathname === "/api/control/jobs")
      return json({ jobs: [], total: 0, page: 1, page_size: 10 });
    if (path.endsWith("/api/control/start")) {
      return new Response("result root is not writable", { status: 400 });
    }
    return json({});
  });
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  render(
    <QueryClientProvider client={client}>
      <HashRouter>
        <Control settings={{ control_enabled: true, grafana_url: null }} />
      </HashRouter>
    </QueryClientProvider>,
  );
  await screen.findByRole("option", { name: "run.yaml" });
  fireEvent.change(screen.getByRole("combobox", { name: "测试配置" }), {
    target: { value: "run.yaml" },
  });
  await screen.findByText("preview-model");
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "启动测试" })).toBeEnabled(),
  );
  fireEvent.click(screen.getByRole("button", { name: "启动测试" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "结果目录不可写，测试没有启动。",
  );
  expect(screen.getByText("result root is not writable")).toBeInTheDocument();
  expect(screen.queryByText(/启动请求已受理/)).not.toBeInTheDocument();
  expect(notify.error).toHaveBeenCalledWith(
    "未能确认启动请求",
    expect.objectContaining({
      id: vi.mocked(notify.loading).mock.results[0]?.value,
      description: expect.stringContaining("run.yaml"),
    }),
  );
});

it("updates one start notification and blocks duplicate submissions while awaiting acceptance", async () => {
  let accept!: (response: Response) => void;
  const fetch = renderControl(
    { control_enabled: true, grafana_url: null },
    (url) =>
      url.pathname === "/api/control/start"
        ? new Promise<Response>((resolve) => {
            accept = resolve;
          })
        : undefined,
  );
  await screen.findByRole("option", { name: "nested/run.yaml" });
  fireEvent.change(screen.getByRole("combobox", { name: "测试配置" }), {
    target: { value: "nested/run.yaml" },
  });
  await screen.findByText("preview-model");
  const button = screen.getByRole("button", { name: "启动测试" });
  await waitFor(() => expect(button).toBeEnabled());
  const form = button.closest("form")!;
  fireEvent.submit(form);
  fireEvent.submit(form);
  await waitFor(() => expect(notify.loading).toHaveBeenCalledTimes(1));
  expect(notify.success).not.toHaveBeenCalled();
  expect(button).toBeDisabled();
  expect(
    fetch.mock.calls.filter(([url]) => url.pathname === "/api/control/start"),
  ).toHaveLength(1);
  await act(async () =>
    accept(new Response(JSON.stringify({ id: "run-new" }))),
  );
  await waitFor(() =>
    expect(notify.success).toHaveBeenCalledWith(
      "启动请求已受理",
      expect.objectContaining({
        id: vi.mocked(notify.loading).mock.results[0]?.value,
        description: expect.stringContaining("run-new"),
      }),
    ),
  );
  expect(screen.queryByText("测试已成功完成")).not.toBeInTheDocument();
  await waitFor(() => expect(window.location.hash).toBe("#/runs/run-new"));
});

it("keeps cancellation error identity readable and permits a fresh confirmed retry", async () => {
  let attempts = 0;
  const fetch = renderControl(
    { control_enabled: true, grafana_url: null },
    (url) => {
      if (url.pathname !== "/api/control/cancel") return;
      attempts += 1;
      return attempts === 1
        ? new Response("process handle not owned by this service", {
            status: 404,
          })
        : new Response(JSON.stringify({ cancel_requested: true }));
    },
  );
  const cancel = await screen.findByRole("button", { name: "停止测试" });
  fireEvent.click(cancel);
  fireEvent.click(screen.getByRole("button", { name: "确认停止" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "process handle not owned by this service",
  );
  expect(notify.error).toHaveBeenCalledWith(
    "未能确认停止请求",
    expect.objectContaining({
      id: vi.mocked(notify.loading).mock.results[0]?.value,
      description: expect.stringContaining("run-1"),
    }),
  );
  await waitFor(() => expect(cancel).toBeEnabled());
  expect(cancel).toHaveFocus();
  fireEvent.click(cancel);
  fireEvent.click(screen.getByRole("button", { name: "确认停止" }));
  await waitFor(() =>
    expect(notify.success).toHaveBeenCalledWith(
      "任务已停止",
      expect.objectContaining({
        id: vi.mocked(notify.loading).mock.results[1]?.value,
        description: expect.stringContaining("已写入的结果仍可查看"),
      }),
    ),
  );
  expect(
    fetch.mock.calls.filter(([url]) => url.pathname === "/api/control/cancel"),
  ).toHaveLength(2);
  const initialId = vi.mocked(notify.loading).mock.calls[0]?.[1]?.id;
  expect(initialId).toEqual(expect.any(String));
  expect(vi.mocked(notify.loading).mock.calls[1]?.[1]?.id).toBe(initialId);
});

it("uses the newly selected config for an explicit retry after start failure", async () => {
  let attempts = 0;
  const fetch = renderControl(
    { control_enabled: true, grafana_url: null },
    (url) => {
      if (url.pathname === "/api/control/configs")
        return new Response(
          JSON.stringify({ configs: ["nested/run.yaml", "other.yaml"] }),
        );
      if (url.pathname !== "/api/control/start") return;
      attempts += 1;
      return attempts === 1
        ? new Response("cannot execute perf-benchmark CLI", { status: 400 })
        : new Response(JSON.stringify({ id: "handle-other" }));
    },
  );
  await screen.findByRole("option", { name: "other.yaml" });
  fireEvent.change(screen.getByRole("combobox", { name: "测试配置" }), {
    target: { value: "nested/run.yaml" },
  });
  await screen.findByText("preview-model");
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "启动测试" })).toBeEnabled(),
  );
  fireEvent.click(screen.getByRole("button", { name: "启动测试" }));
  await screen.findByRole("alert");
  expect(vi.mocked(notify.error).mock.calls[0]?.[1]).toEqual(
    expect.objectContaining({
      description: expect.stringContaining("nested/run.yaml"),
    }),
  );
  expect(vi.mocked(notify.error).mock.calls[0]?.[1]).not.toHaveProperty(
    "action",
  );
  fireEvent.change(screen.getByRole("combobox", { name: "测试配置" }), {
    target: { value: "other.yaml" },
  });
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "启动测试" })).toBeEnabled(),
  );
  fireEvent.click(screen.getByRole("button", { name: "启动测试" }));
  await waitFor(() =>
    expect(notify.success).toHaveBeenCalledWith(
      "启动请求已受理",
      expect.objectContaining({
        description: expect.stringContaining("other.yaml"),
      }),
    ),
  );
  expect(
    fetch.mock.calls
      .filter(([url]) => url.pathname === "/api/control/start")
      .map(([, init]) => JSON.parse(String(init?.body))),
  ).toEqual([{ config: "nested/run.yaml" }, { config: "other.yaml" }]);
  const initialId = vi.mocked(notify.loading).mock.calls[0]?.[1]?.id;
  expect(initialId).toEqual(expect.any(String));
  expect(vi.mocked(notify.loading).mock.calls[1]?.[1]).toEqual({
    id: initialId,
    description: "other.yaml",
  });
});

it("keeps notification identities separate for distinct Control instances", async () => {
  renderControl({ control_enabled: true, grafana_url: null });
  fireEvent.click(await screen.findByRole("button", { name: "停止测试" }));
  fireEvent.click(screen.getByRole("button", { name: "确认停止" }));
  await waitFor(() => expect(notify.success).toHaveBeenCalledTimes(1));
  const firstId = vi.mocked(notify.loading).mock.calls[0]?.[1]?.id;
  expect(firstId).toEqual(expect.any(String));
  cleanup();
  renderControl({ control_enabled: true, grafana_url: null });
  fireEvent.click(await screen.findByRole("button", { name: "停止测试" }));
  fireEvent.click(screen.getByRole("button", { name: "确认停止" }));
  await waitFor(() => expect(notify.success).toHaveBeenCalledTimes(2));
  const secondId = vi.mocked(notify.loading).mock.calls[1]?.[1]?.id;
  expect(secondId).toEqual(expect.any(String));
  expect(secondId).not.toBe(firstId);
});

it("opens the accepted task while the jobs refresh is still pending", async () => {
  let reads = 0;
  let releaseRefresh!: (response: Response) => void;
  const fetch = renderControl(
    { control_enabled: true, grafana_url: null },
    (url) => {
      if (url.pathname !== "/api/control/jobs") return;
      reads += 1;
      if (reads > 1)
        return new Promise<Response>((resolve) => {
          releaseRefresh = resolve;
        });
    },
  );
  await screen.findByRole("option", { name: "nested/run.yaml" });
  fireEvent.change(screen.getByRole("combobox", { name: "测试配置" }), {
    target: { value: "nested/run.yaml" },
  });
  await screen.findByText("preview-model");
  const button = screen.getByRole("button", { name: "启动测试" });
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.click(button);
  await waitFor(() => expect(reads).toBe(2));
  try {
    await waitFor(() => expect(window.location.hash).toBe("#/runs/run-new"));
    expect(
      fetch.mock.calls.filter(([url]) => url.pathname === "/api/control/start"),
    ).toHaveLength(1);
  } finally {
    await act(async () =>
      releaseRefresh(
        new Response(
          JSON.stringify({ jobs: [], total: 0, page: 1, page_size: 10 }),
        ),
      ),
    );
  }
});

it("keeps a pending control submission locked after leaving and remounting the page", async () => {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  let rejectStart!: (response: Response) => void;
  const fetch = renderControl(
    { control_enabled: true, grafana_url: null },
    (url) =>
      url.pathname === "/api/control/start"
        ? new Promise<Response>((resolve) => {
            rejectStart = resolve;
          })
        : undefined,
    client,
  );
  await screen.findByRole("option", { name: "nested/run.yaml" });
  fireEvent.change(screen.getByRole("combobox", { name: "测试配置" }), {
    target: { value: "nested/run.yaml" },
  });
  await screen.findByText("preview-model");
  const initialButton = screen.getByRole("button", { name: "启动测试" });
  await waitFor(() => expect(initialButton).toBeEnabled());
  fireEvent.click(initialButton);
  await waitFor(() => expect(initialButton).toBeDisabled());
  cleanup();
  const remountedFetch = renderControl(
    { control_enabled: true, grafana_url: null },
    undefined,
    client,
  );
  await screen.findByText("preview-model");
  try {
    const button = screen.getByRole("button", { name: "正在启动…" });
    expect(button).toBeDisabled();
    expect(screen.getByRole("status")).toHaveTextContent("nested/run.yaml");
    expect(screen.getByRole("button", { name: "停止测试" })).toBeDisabled();
    fireEvent.submit(button.closest("form")!);
    expect(
      remountedFetch.mock.calls.filter(
        ([url]) => url.pathname === "/api/control/start",
      ),
    ).toHaveLength(0);
    expect(
      fetch.mock.calls.filter(([url]) => url.pathname === "/api/control/start"),
    ).toHaveLength(1);
  } finally {
    await act(async () =>
      rejectStart(
        new Response("cannot execute perf-benchmark CLI", { status: 400 }),
      ),
    );
  }
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "启动测试" })).toBeEnabled(),
  );
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "启动测试" }));
  await waitFor(() =>
    expect(
      remountedFetch.mock.calls.filter(
        ([url]) => url.pathname === "/api/control/start",
      ),
    ).toHaveLength(1),
  );
});

function posted(fetch: ReturnType<typeof vi.fn>, path: string) {
  const call = fetch.mock.calls.find(
    ([url, init]) =>
      String(url).endsWith(path) &&
      (init as RequestInit | undefined)?.method === "POST",
  );
  const init = call?.[1] as RequestInit | undefined;
  expect(init?.headers).toMatchObject({ "Content-Type": "application/json" });
  return JSON.parse(String(init?.body));
}

it("imports inline, selects the new scenario and waits for an explicit start", async () => {
  let uploaded = false;
  const fetch = renderControl(
    { control_enabled: true, grafana_url: null },
    (url) => {
      if (url.pathname === "/api/control/upload") {
        uploaded = true;
        return new Response(JSON.stringify({ config: "fresh.yaml" }));
      }
      if (url.pathname === "/api/control/configs")
        return new Response(
          JSON.stringify({
            configs: uploaded
              ? ["nested/run.yaml", "fresh.yaml"]
              : ["nested/run.yaml"],
          }),
        );
    },
  );
  const file = new File(["name: imported"], "fresh.yaml");
  Object.defineProperty(file, "text", { value: async () => "name: imported" });
  fireEvent.change(screen.getByLabelText("场景 YAML"), {
    target: { files: [file] },
  });
  fireEvent.submit(
    screen.getByRole("button", { name: "校验并上传" }).closest("form")!,
  );
  await waitFor(() =>
    expect(screen.getByRole("combobox", { name: "测试配置" })).toHaveValue(
      "fresh.yaml",
    ),
  );
  await screen.findByText("preview-model");
  expect(window.location.hash).toContain("config=fresh.yaml");
  expect(posted(fetch, "/api/control/upload")).toEqual({
    name: "fresh.yaml",
    content: "name: imported",
  });
  expect(
    fetch.mock.calls.filter(([url]) => url.pathname === "/api/control/start"),
  ).toHaveLength(0);
});

it.each([
  ["wrong.txt", "name: sample"],
  ["empty.yaml", ""],
  ["large.yml", "x".repeat(262145)],
])(
  "rejects invalid inline scenario %s without uploading",
  async (name, content) => {
    const fetch = renderControl({ control_enabled: true, grafana_url: null });
    fireEvent.change(screen.getByLabelText("场景 YAML"), {
      target: { files: [new File([content], name)] },
    });
    fireEvent.submit(
      screen.getByRole("button", { name: "校验并上传" }).closest("form")!,
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("256 KB");
    expect(
      fetch.mock.calls.filter(
        ([url]) => url.pathname === "/api/control/upload",
      ),
    ).toHaveLength(0);
  },
);

it("deduplicates inline uploads and retains only safe metadata in the mutation cache", async () => {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  let complete!: (response: Response) => void;
  const fetch = renderControl(
    { control_enabled: true, grafana_url: null },
    (url) =>
      url.pathname === "/api/control/upload"
        ? new Promise<Response>((resolve) => {
            complete = resolve;
          })
        : undefined,
    client,
  );
  const file = new File(["private-content"], "fresh.yaml");
  Object.defineProperty(file, "text", { value: async () => "private-content" });
  fireEvent.change(screen.getByLabelText("场景 YAML"), {
    target: { files: [file] },
  });
  const form = screen
    .getByRole("button", { name: "校验并上传" })
    .closest("form")!;
  fireEvent.submit(form);
  fireEvent.submit(form);
  await waitFor(() =>
    expect(
      fetch.mock.calls.filter(
        ([url]) => url.pathname === "/api/control/upload",
      ),
    ).toHaveLength(1),
  );
  expect(screen.getByLabelText("场景 YAML")).toBeDisabled();
  const variables = client
    .getMutationCache()
    .getAll()
    .map((mutation) => mutation.state.variables);
  expect(variables).toEqual([
    expect.objectContaining({
      name: "fresh.yaml",
      operationId: expect.any(String),
      notificationId: expect.any(String),
    }),
  ]);
  expect(JSON.stringify(variables)).not.toContain("private-content");
  expect(Object.keys(variables[0] as object).sort()).toEqual([
    "name",
    "notificationId",
    "operationId",
  ]);
  await act(async () =>
    complete(new Response("invalid YAML", { status: 400 })),
  );
  expect(await screen.findByRole("alert")).toHaveTextContent("invalid YAML");
  expect(window.location.hash).not.toContain("fresh.yaml");
});

it("ignores a cached successful import when mounting with an explicit configuration", async () => {
  window.location.hash = "#/control?config=nested%2Frun.yaml";
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  client.getMutationCache().build(
    client,
    { mutationKey: ["scenario-upload"] },
    {
      context: undefined,
      data: { config: "old.yaml" },
      error: null,
      failureCount: 0,
      failureReason: null,
      isPaused: false,
      status: "success",
      variables: {
        name: "old.yaml",
        operationId: "old",
        notificationId: "old",
      },
      submittedAt: 1,
    },
  );
  renderControl(
    { control_enabled: true, grafana_url: null },
    undefined,
    client,
  );
  await screen.findByText("preview-model");
  expect(screen.getByRole("combobox", { name: "测试配置" })).toHaveValue(
    "nested/run.yaml",
  );
  expect(window.location.hash).toContain("config=nested%2Frun.yaml");
});

it("does not revive follow-up when acceptance arrives after a configuration round trip", async () => {
  window.location.hash = "#/control?config=nested%2Frun.yaml";
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  let accept!: (response: Response) => void;
  renderControl(
    { control_enabled: true, grafana_url: null },
    (url) =>
      url.pathname === "/api/control/start"
        ? new Promise<Response>((resolve) => {
            accept = resolve;
          })
        : undefined,
    client,
  );
  await screen.findByText("preview-model");
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "启动测试" })).toBeEnabled(),
  );
  fireEvent.click(screen.getByRole("button", { name: "启动测试" }));
  await waitFor(() =>
    expect(screen.getByRole("status")).toHaveTextContent("确认"),
  );
  for (const hash of ["#/control", "#/control?config=nested%2Frun.yaml"]) {
    await act(async () => {
      window.history.pushState(null, "", hash);
      window.dispatchEvent(new PopStateEvent("popstate"));
    });
  }
  await act(async () =>
    accept(new Response(JSON.stringify({ id: "late-run" }))),
  );
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "启动测试" })).toBeEnabled(),
  );
  await act(async () =>
    client.setQueryData(["api", "/api/control/jobs?page=1&page_size=10"], {
      total: 1,
      page: 1,
      page_size: 10,
      jobs: [
        {
          id: "late-run",
          config: "nested/run.yaml",
          status: "running",
          can_cancel: true,
          process_state: "running",
          run_id: "late-run",
        },
      ],
    }),
  );
  await waitFor(() =>
    expect(screen.getByRole("link", { name: "查看任务" })).toHaveAttribute(
      "href",
      "#/runs/late-run",
    ),
  );
  expect(window.location.hash).toContain("/control");
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
});

it("never follows a job inferred from an uncertain submission or resends automatically", async () => {
  window.location.hash = "#/control?config=nested%2Frun.yaml";
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const fetch = renderControl(
    { control_enabled: true, grafana_url: null },
    (url) => {
      if (url.pathname === "/api/control/start")
        throw new TypeError("connection lost");
    },
    client,
  );
  await screen.findByText("preview-model");
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "启动测试" })).toBeEnabled(),
  );
  fireEvent.click(screen.getByRole("button", { name: "启动测试" }));
  await screen.findByRole("alert");
  await act(async () =>
    client.setQueryData(["api", "/api/control/jobs?page=1&page_size=10"], {
      total: 1,
      page: 1,
      page_size: 10,
      jobs: [
        {
          id: "maybe-run",
          config: "nested/run.yaml",
          status: "running",
          can_cancel: true,
          process_state: "running",
          run_id: "maybe-run",
        },
      ],
    }),
  );
  await waitFor(() =>
    expect(screen.getByRole("link", { name: "查看任务" })).toHaveAttribute(
      "href",
      "#/runs/maybe-run",
    ),
  );
  expect(window.location.hash).toContain("/control");
  expect(
    fetch.mock.calls.filter(([url]) => url.pathname === "/api/control/start"),
  ).toHaveLength(1);
});

it("shows the imported selection while the catalog refresh is still pending", async () => {
  let reads = 0;
  let release!: (response: Response) => void;
  renderControl({ control_enabled: true, grafana_url: null }, (url) => {
    if (url.pathname === "/api/control/configs" && ++reads > 1)
      return new Promise<Response>((resolve) => {
        release = resolve;
      });
    if (url.pathname === "/api/control/upload")
      return new Response(JSON.stringify({ config: "new-selection.yaml" }));
  });
  await screen.findByRole("option", { name: "nested/run.yaml" });
  const file = new File(["name: imported"], "new-selection.yaml");
  Object.defineProperty(file, "text", { value: async () => "name: imported" });
  fireEvent.change(screen.getByLabelText("场景 YAML"), {
    target: { files: [file] },
  });
  fireEvent.click(screen.getByRole("button", { name: "校验并上传" }));
  try {
    await waitFor(() => expect(reads).toBe(2));
    await screen.findByText("preview-model");
    expect(screen.getByRole("combobox", { name: "测试配置" })).toHaveValue(
      "new-selection.yaml",
    );
  } finally {
    await act(async () =>
      release(
        new Response(JSON.stringify({ configs: ["new-selection.yaml"] })),
      ),
    );
  }
});
