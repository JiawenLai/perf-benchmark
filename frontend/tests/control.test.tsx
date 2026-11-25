import { afterEach, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { HashRouter } from "react-router-dom";
import Control from "../src/pages/Control";
import ControlPreview from "../src/ControlPreview";
import PresetFields, { readPreset } from "../src/PresetFields";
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

it("renders native array and ratio placeholders and checks the per-point count", () => {
  const count = "/pipeline/scheduler/settings/stop/session_count";
  const points = "/pipeline/scheduler/settings/sweep/values";
  const ratio = "/generate_dataset/shared_prefix_ratio";
  const fields = {
    [points]: { kind: "INT[]", required: true, hint: "1,2,4" },
    [count]: {
      kind: "INT[]",
      required: true,
      hint: "100,200,400",
      concurrency: points,
    },
    [ratio]: { kind: "FLOAT", required: true, hint: "0.5 表示一半" },
  } as const;
  render(
    <form aria-label="参数">
      <PresetFields fields={fields} />
    </form>,
  );
  const form = screen.getByRole("form") as HTMLFormElement;
  const fill = (label: string, value: string) =>
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  expect(screen.queryByRole("combobox")).toBeNull();
  expect(
    screen.getByRole("spinbutton", { name: "共享输入比例" }),
  ).toHaveAttribute("placeholder", fields[ratio].hint);
  fill("并发档位", "1,2,4");
  fill("共享输入比例", "0.5");
  for (const invalid of ["100", "100,200", "0,200,400"]) {
    fill("每个并发档位测试的数据条数", invalid);
    expect(readPreset(form, fields)).toBeNull();
  }
  fill("每个并发档位测试的数据条数", "100，200，400");
  expect(readPreset(form, fields)).toEqual({
    [points]: [1, 2, 4],
    [count]: [100, 200, 400],
    [ratio]: 0.5,
  });
  fill("共享输入比例", "50");
  expect(readPreset(form, fields)).toBeNull();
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

it("posts the selected YAML without loading or displaying task history", async () => {
  const fetch = renderControl({
    control_enabled: true,
    grafana_url: null,
  });
  expect(screen.getByText(/关闭网页仍会继续运行/)).toBeInTheDocument();
  await screen.findByRole("option", { name: "nested/run.yaml" });

  expect(screen.queryByText("已启动的测试")).not.toBeInTheDocument();
  expect(screen.getByRole("link", { name: "查看任务列表" })).toHaveAttribute(
    "href",
    "#/runs",
  );
  expect(
    fetch.mock.calls.some(([url]) => url.pathname === "/api/control/jobs"),
  ).toBe(false);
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
        id: vi.mocked(notify.loading).mock.results[0]?.value,
      }),
    ),
  );
  expect(posted(fetch, "/api/control/start")).toEqual({
    config: "nested/run.yaml",
  });
});

it("starts a preset with edited target and load fields", async () => {
  const fields = {
    "/observation/targets/gpu": {
      required: false,
      kind: "STR[]",
      hint: "例如 http://gpu-host:9400/metrics",
    },
    "/observation/targets/engines": {
      required: false,
      kind: "STR",
      hint: "例如 http://model-host:8000/metrics",
    },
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
  const monitors = screen.getByText("服务监控（选填）");
  expect(monitors.closest("details")).not.toHaveAttribute("open");
  fireEvent.click(monitors);
  expect(screen.getByLabelText("GPU/NPU Exporter 地址")).toHaveAttribute(
    "placeholder",
    fields["/observation/targets/gpu"].hint,
  );
  for (const [label, invalid, valid] of [
    [
      "GPU/NPU Exporter 地址",
      "http://a:9400/metrics\nftp://b",
      "http://a:9400/metrics,https://b:8082/metrics, http://c/metrics\nhttp://d/metrics",
    ],
    [
      "GPU/NPU Exporter 地址",
      "http://a/metrics，http://b/metrics",
      "http://a:9400/metrics,https://b:8082/metrics, http://c/metrics\nhttp://d/metrics",
    ],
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
        "/observation/targets/gpu": [
          "http://a:9400/metrics",
          "https://b:8082/metrics",
          "http://c/metrics",
          "http://d/metrics",
        ],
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
  expect(screen.queryByLabelText("场景 YAML")).not.toBeInTheDocument();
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
    expect(
      screen.queryByRole("button", { name: "停止测试" }),
    ).not.toBeInTheDocument();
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
  expect(window.location.hash).toContain("/control");
  expect(
    fetch.mock.calls.filter(([url]) => url.pathname === "/api/control/start"),
  ).toHaveLength(1);
});
