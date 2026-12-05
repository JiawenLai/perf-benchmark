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

it("prefills the scenario seed and submits an edited integer including zero", () => {
  const fields = {
    "/seed": {
      kind: "INT",
      hint: "相同种子可重现合成数据",
      required: false,
      default: 2026,
    },
  } as const;
  render(
    <form aria-label="种子表单">
      <PresetFields fields={fields} />
    </form>,
  );
  const form = screen.getByRole("form") as HTMLFormElement;
  const seed = screen.getByRole("spinbutton", { name: "随机种子" });
  expect(seed).toHaveValue(2026);
  expect(readPreset(form, fields)).toEqual({ "/seed": 2026 });
  fireEvent.change(seed, { target: { value: "0" } });
  expect(readPreset(form, fields)).toEqual({ "/seed": 0 });
  fireEvent.change(seed, { target: { value: "" } });
  expect(readPreset(form, fields)).toEqual({});
});

it("renders template-supplied token fields and boolean choices at arbitrary YAML paths", () => {
  const size = "/metadata/budget",
    mode = "/metadata/behavior";
  const fields = {
    [size]: {
      kind: "STR",
      required: false,
      label: "长度",
      default: "1K",
      hint: "1K = 1024",
      pattern: "[1-9][0-9]{0,15}[Kk]?",
    },
    [mode]: {
      kind: "BOOL",
      required: false,
      label: "输出方式",
      default: false,
      hint: "按场景选择",
      options: [
        { value: false, label: "最多输出" },
        { value: true, label: "固定输出" },
      ],
    },
  } as const;
  render(
    <form aria-label="参数">
      <PresetFields fields={fields} />
    </form>,
  );
  const form = screen.getByRole("form") as HTMLFormElement;
  const amount = screen.getByRole("textbox", { name: "长度" });
  const select = screen.getByRole("combobox", { name: "输出方式" });
  expect(amount).toHaveValue("1K");
  expect(select).toHaveDisplayValue("最多输出");
  expect(readPreset(form, fields)).toEqual({ [size]: "1K", [mode]: false });
  fireEvent.change(amount, { target: { value: "4k" } });
  fireEvent.change(select, { target: { value: "true" } });
  expect(readPreset(form, fields)).toEqual({ [size]: "4k", [mode]: true });
  fireEvent.change(amount, { target: { value: "0K" } });
  expect(readPreset(form, fields)).toBeNull();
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
      pairedWith: points,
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

it("pairs fractional request rates with the session counts in the submitted order", () => {
  const points = "/pipeline/scheduler/settings/sweep/values";
  const count = "/pipeline/scheduler/settings/stop/session_count";
  const fields = {
    [points]: {
      kind: "FLOAT[]",
      required: true,
      hint: "0.5,2",
      sweepAxis: "request_rate",
    },
    [count]: {
      kind: "INT[]",
      required: true,
      hint: "5,20",
      pairedWith: points,
      sweepAxis: "request_rate",
    },
  } as const;
  render(
    <form aria-label="速率扫描">
      <PresetFields fields={fields} />
    </form>,
  );
  const form = screen.getByRole("form") as HTMLFormElement;
  const rates = screen.getByLabelText("请求速率档位（req/s）");
  const counts = screen.getByLabelText("每个速率档位测试的数据条数");
  fireEvent.change(counts, { target: { value: "5,20" } });
  for (const invalid of ["0,2", "1,1.0", "1,Infinity", "1,0x10", "1,"]) {
    fireEvent.change(rates, { target: { value: invalid } });
    expect(readPreset(form, fields)).toBeNull();
  }
  fireEvent.change(rates, { target: { value: ".5，2" } });
  expect(screen.getByRole("row", { name: ".5 5" })).toBeVisible();
  expect(screen.getByRole("row", { name: "2 20" })).toBeVisible();
  expect(readPreset(form, fields)).toEqual({
    [points]: [0.5, 2],
    [count]: [5, 20],
  });
  expect(screen.queryByText("预热")).toBeNull();
});

it("validates each session cap against its own concurrency", () => {
  const points = "/pipeline/scheduler/settings/sweep/values";
  const cap = "/pipeline/scheduler/settings/max_active_sessions";
  const fields = {
    [points]: {
      kind: "INT[]",
      required: true,
      hint: "",
      sweepAxis: "max_concurrency",
    },
    [cap]: {
      kind: "INT[]",
      required: true,
      hint: "",
      minimumFrom: points,
      pairedWith: points,
      sweepAxis: "max_concurrency",
      allowScalar: true,
    },
  } as const;
  render(
    <form aria-label="多轮并发">
      <PresetFields fields={fields} />
    </form>,
  );
  const form = screen.getByRole("form") as HTMLFormElement;
  fireEvent.change(screen.getByLabelText("并发档位"), {
    target: { value: "2,8" },
  });
  const caps = screen.getByLabelText("活跃会话上限");
  fireEvent.change(caps, { target: { value: "4" } });
  expect(readPreset(form, fields)).toBeNull();
  fireEvent.change(caps, { target: { value: "8" } });
  expect(readPreset(form, fields)).toEqual({ [points]: [2, 8], [cap]: 8 });
  expect(screen.getByRole("row", { name: "2 8" })).toBeVisible();
  expect(screen.getByRole("row", { name: "8 8" })).toBeVisible();
  fireEvent.change(caps, { target: { value: "4,7" } });
  expect(readPreset(form, fields)).toBeNull();
  fireEvent.change(caps, { target: { value: "2,8" } });
  expect(readPreset(form, fields)).toEqual({ [points]: [2, 8], [cap]: [2, 8] });
});

it("pairs newly enabled per-tier counts with the displayed sweep values, including edits made before enabling them", () => {
  const points = "/pipeline/scheduler/settings/sweep/values";
  const counts = "/pipeline/scheduler/settings/stop/session_count";
  const sweep = {
    [points]: {
      kind: "INT[]",
      hint: "",
      required: false,
      default: "1,4",
      sweepAxis: "max_concurrency",
    },
  } as const;
  const withCounts = {
    ...sweep,
    [counts]: {
      kind: "INT[]",
      hint: "",
      required: true,
      default: "10,40",
      pairedWith: points,
    },
  } as const;
  const page = render(<PresetFields fields={withCounts} />);
  expect(screen.getByRole("row", { name: "1 10" })).toBeVisible();
  expect(screen.getByRole("row", { name: "4 40" })).toBeVisible();
  page.rerender(<PresetFields fields={sweep} />);
  fireEvent.change(screen.getByLabelText("并发档位"), {
    target: { value: "2,8" },
  });
  page.rerender(<PresetFields fields={withCounts} />);
  expect(screen.getByRole("row", { name: "2 10" })).toBeVisible();
  expect(screen.getByRole("row", { name: "8 40" })).toBeVisible();
});

it("shows the backend dataset directory and submits the path behind a selected name", () => {
  const key = "/pipeline/loader/settings/data_files";
  const fields = {
    [key]: {
      kind: "STR",
      required: true,
      hint: "目录 /another/deployment/datasets",
      picker: "dataset",
      choices: [
        { value: "openqa/openqa.jsonl", label: "openqa" },
        { value: "multi/test", label: "multi / test" },
      ],
    },
  } as const;
  render(
    <form aria-label="参数">
      <PresetFields fields={fields} />
    </form>,
  );
  const form = screen.getByRole("form") as HTMLFormElement;
  const field = screen.getByRole("combobox", { name: "数据集路径" });
  expect(field).toBeRequired();
  expect(field).toHaveAccessibleDescription(/another\/deployment\/datasets/);
  expect(readPreset(form, fields)).toBeNull();
  fireEvent.change(field, { target: { value: "openqa.jsonl" } });
  fireEvent.keyDown(field, { key: "ArrowDown" });
  fireEvent.keyDown(field, { key: "Enter" });
  expect(field).toHaveValue("openqa");
  expect(readPreset(form, fields)).toEqual({ [key]: "openqa/openqa.jsonl" });
  fireEvent.change(field, { target: { value: "extra/my-file.jsonl" } });
  expect(readPreset(form, fields)).toEqual({ [key]: "extra/my-file.jsonl" });
});

it("searches official model IDs and submits the selected tokenizer directory", () => {
  const key = "/pipeline/normalization/settings/tokenizer_path";
  const fields = {
    [key]: {
      kind: "STR",
      required: true,
      hint: "补充目录 /work/tokenizer",
      choices: [
        { value: "Qwen/Qwen3.6-27B", label: "Qwen/Qwen3.6-27B" },
        { value: "Qwen/Qwen3.6-27B-FP8", label: "Qwen/Qwen3.6-27B-FP8" },
        { value: "zai-org/GLM-5.3", label: "zai-org/GLM-5.3" },
      ],
    },
  } as const;
  render(
    <form aria-label="参数">
      <PresetFields fields={fields} />
    </form>,
  );
  const form = screen.getByRole("form") as HTMLFormElement;
  const choice = screen.getByRole("combobox", { name: "Tokenizer" });
  expect(choice).toBeRequired();
  expect(readPreset(form, fields)).toBeNull();
  fireEvent.focus(choice);
  fireEvent.change(choice, { target: { value: "fp8" } });
  expect(screen.getAllByRole("option")).toHaveLength(1);
  expect(readPreset(form, fields)).toBeNull();
  fireEvent.keyDown(choice, { key: "ArrowDown" });
  fireEvent.keyDown(choice, { key: "Enter" });
  expect(screen.queryByRole("listbox")).toBeNull();
  expect(readPreset(form, fields)).toEqual({ [key]: "Qwen/Qwen3.6-27B-FP8" });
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
  fireEvent.change(screen.getByRole("combobox", { name: "测试方法" }), {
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

it("selects a registered dataset by name and submits its ID, version, and selected scope", async () => {
  const dataset = {
    id: "registered-openqa",
    revision: "revision-1",
    display_name: "离线问答",
    normalization: "openqa",
    default_source: "train",
    sources: [
      {
        id: "train",
        split: "train",
        paths: ["/current/deployment/datasets/qa/train.jsonl"],
        recursive: false,
      },
      {
        id: "test",
        split: "train",
        paths: ["/current/deployment/datasets/qa/test"],
        recursive: true,
      },
    ],
  };
  const fetch = renderControl(
    { control_enabled: true, grafana_url: null },
    (url) =>
      url.pathname === "/api/control/config"
        ? Response.json({
            config: "nested/run.yaml",
            items: [],
            fields: {},
            dataset: { fixed: false, items: [dataset] },
          })
        : undefined,
  );
  await screen.findByRole("option", { name: "nested/run.yaml" });
  fireEvent.change(screen.getByRole("combobox", { name: "测试方法" }), {
    target: { value: "nested/run.yaml" },
  });
  const picker = await screen.findByRole("combobox", { name: "数据集" });
  expect(screen.queryByLabelText("数据集路径")).not.toBeInTheDocument();
  fireEvent.change(picker, { target: { value: "离线" } });
  fireEvent.click(screen.getByRole("button", { name: "启动测试" }));
  expect(
    fetch.mock.calls.some(([url]) => url.pathname === "/api/control/start"),
  ).toBe(false);
  fireEvent.click(screen.getByRole("option", { name: /离线问答/ }));
  expect(picker).toHaveValue("离线问答");
  const scope = screen.getByRole("combobox", { name: "读取范围" });
  expect(scope).toHaveValue("train");
  fireEvent.change(scope, { target: { value: "test" } });
  expect(
    screen.getByText("/current/deployment/datasets/qa/test"),
  ).toBeVisible();
  expect(screen.getByText(/递归读取/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "启动测试" }));
  await waitFor(() =>
    expect(posted(fetch, "/api/control/start")).toEqual({
      config: "nested/run.yaml",
      parameters: {},
      dataset: { id: dataset.id, revision: dataset.revision, source: "test" },
    }),
  );
});

function registration(id: string, name: string) {
  return {
    id,
    display_name: name,
    revision: "rev-" + id,
    normalization: "openqa",
    default_source: "train",
    sources: [
      { id: "train", split: "train", paths: [id + ".jsonl"], recursive: false },
    ],
  };
}

it("selects a method and compatible registration before resolving its options and submitting only the active parameters", async () => {
  const name = "flexible.yaml";
  const dataset = { fixed: false, items: [registration("qa", "离线问答")] };
  const modes = [
    { value: "count", label: "按数量" },
    { value: "duration", label: "按时长" },
  ];
  function variant(mode: string) {
    const count = mode === "count";
    return Response.json({
      config: name,
      group: "dataset",
      dataset,
      items: [],
      controls: {
        stop: { label: "停止条件", value: mode, options: modes },
        ...(count
          ? {
              rounds: {
                label: "轮次策略",
                value: "once",
                advanced: true,
                options: [
                  { value: "once", label: "单轮" },
                  { value: "repeat", label: "重复" },
                ],
              },
            }
          : {}),
      },
      fields: {
        "/target": { kind: "STR", label: "测试目标", hint: "", required: true },
        "/model": {
          kind: "STR",
          label: "模型名称",
          hint: "",
          required: false,
          modelDiscovery: { baseUrl: "/target" },
        },
        [count ? "/count" : "/duration"]: {
          kind: "STR",
          label: count ? "测试条数" : "持续时间",
          default: count ? "10" : "20m",
          hint: "",
          required: true,
        },
        "/detail": {
          kind: "STR",
          label: "附加标记",
          hint: "",
          required: false,
          advanced: true,
        },
      },
    });
  }
  let finish!: (response: Response) => void;
  const delayed = new Promise<Response>((resolve) => {
    finish = resolve;
  });
  const fetch = renderControl(
    { control_enabled: true, grafana_url: null },
    (url) => {
      if (url.pathname === "/api/control/models")
        return Response.json({ models: ["model-a", "model-b"] });
      if (url.pathname === "/api/control/configs")
        return Response.json({
          configs: [name, "synthetic.yaml", "custom.yaml"],
          titles: { [name]: "固定并发", "synthetic.yaml": "随机对话" },
          groups: { [name]: "dataset", "synthetic.yaml": "generated" },
        });
      if (url.pathname !== "/api/control/config") return;
      if (!url.searchParams.has("dataset"))
        return Response.json({
          config: name,
          group: "dataset",
          dataset,
          items: [],
          fields: {},
          controls: {},
        });
      if (
        url.searchParams.get("dataset") !== "qa" ||
        url.searchParams.get("revision") !== "rev-qa"
      )
        return new Response("wrong registration", { status: 400 });
      const mode = JSON.parse(url.searchParams.get("options") ?? "{}").stop;
      return mode === "duration" ? delayed : variant("count");
    },
  );
  const method = screen.getByRole("combobox", { name: "测试方法" });
  await screen.findByRole("option", { name: "固定并发" });
  expect(
    screen.getByRole("group", { name: "使用已有数据集" }),
  ).toContainElement(screen.getByRole("option", { name: "固定并发" }));
  expect(screen.getByRole("group", { name: "生成测试数据" })).toContainElement(
    screen.getByRole("option", { name: "随机对话" }),
  );
  expect(screen.getByRole("group", { name: "自定义场景" })).toContainElement(
    screen.getByRole("option", { name: "custom.yaml" }),
  );
  fireEvent.change(method, { target: { value: name } });
  const picker = await screen.findByRole("combobox", { name: "数据集" });
  const start = screen.getByRole("button", { name: "启动测试" });
  expect(start).toBeDisabled();
  expect(screen.getByRole("link", { name: /数据集管理/ })).toHaveAttribute(
    "href",
    "#/settings?tab=datasets",
  );
  expect(screen.queryByLabelText("测试目标")).toBeNull();
  fireEvent.focus(picker);
  fireEvent.keyDown(picker, { key: "ArrowDown" });
  fireEvent.keyDown(picker, { key: "Enter" });
  const target = await screen.findByLabelText("测试目标");
  fireEvent.change(target, { target: { value: "http://my-model" } });
  await screen.findByText("找到 2 个模型");
  expect(posted(fetch, "/api/control/models")).toEqual({
    config: name,
    dataset: { id: "qa", revision: "rev-qa", source: "train" },
    options: { stop: "count", rounds: "once" },
    parameters: { "/target": "http://my-model" },
  });
  fireEvent.focus(screen.getByRole("combobox", { name: "模型名称" }));
  fireEvent.click(screen.getByRole("option", { name: "model-b" }));
  const advanced = screen.getByText("高级参数", { selector: "summary" });
  expect(advanced.parentElement).not.toHaveAttribute("open");
  expect(advanced.parentElement).toContainElement(
    screen.getByLabelText("附加标记"),
  );
  expect(advanced.parentElement).toContainElement(
    screen.getByLabelText("轮次策略"),
  );
  fireEvent.change(screen.getByLabelText("停止条件"), {
    target: { value: "duration" },
  });
  expect(start).toBeDisabled();
  fireEvent.submit(start.closest("form")!);
  expect(
    fetch.mock.calls.some(([url]) => url.pathname === "/api/control/start"),
  ).toBe(false);
  await act(async () => {
    finish(variant("duration"));
  });
  expect(await screen.findByLabelText("持续时间")).toHaveValue("20m");
  expect(screen.queryByLabelText("测试条数")).toBeNull();
  expect(screen.queryByLabelText("轮次策略")).toBeNull();
  expect(screen.getByLabelText("测试目标")).toHaveValue("http://my-model");
  expect(screen.getByRole("combobox", { name: "模型名称" })).toHaveValue(
    "model-b",
  );
  expect(picker).toHaveValue("离线问答");
  fireEvent.click(start);
  await waitFor(() =>
    expect(posted(fetch, "/api/control/start")).toEqual({
      config: name,
      dataset: { id: "qa", revision: "rev-qa", source: "train" },
      options: { stop: "duration" },
      parameters: {
        "/target": "http://my-model",
        "/duration": "20m",
        "/model": "model-b",
      },
    }),
  );
});

it("discards a late registration preview and clears launch fields when the selected registration is edited", async () => {
  const name = "custom-dataset-method.yaml";
  const dataset = {
    fixed: false,
    items: [registration("old", "旧集合"), registration("new", "新集合")],
  };
  let settle!: (response: Response) => void;
  const delayed = new Promise<Response>((resolve) => {
    settle = resolve;
  });
  const summary = (id?: string) =>
    Response.json({
      config: name,
      group: "dataset",
      dataset,
      items: [],
      controls: {},
      fields: id
        ? { ["/" + id]: { kind: "STR", required: true, label: id, hint: "" } }
        : {},
    });
  window.location.hash = "#/control?config=" + name;
  const fetch = renderControl(
    { control_enabled: true, grafana_url: null },
    (url) => {
      if (url.pathname === "/api/control/configs")
        return Response.json({
          configs: [name],
          groups: { [name]: "dataset" },
        });
      if (url.pathname !== "/api/control/config") return;
      const id = url.searchParams.get("dataset");
      return id === "old" ? delayed : summary(id ?? undefined);
    },
  );
  const picker = await screen.findByRole("combobox", { name: "数据集" });
  fireEvent.focus(picker);
  fireEvent.click(screen.getByRole("option", { name: /旧集合/ }));
  await waitFor(() =>
    expect(
      fetch.mock.calls.some(
        ([url]) => url.searchParams.get("dataset") === "old",
      ),
    ).toBe(true),
  );
  fireEvent.click(picker);
  fireEvent.click(screen.getByRole("option", { name: /新集合/ }));
  expect(await screen.findByLabelText("new")).toBeVisible();
  await act(async () => {
    settle(summary("old"));
  });
  expect(screen.queryByLabelText("old")).toBeNull();
  expect(picker).toHaveValue("新集合");
  fireEvent.change(picker, { target: { value: "尚未选择" } });
  expect(screen.queryByLabelText("new")).toBeNull();
  expect(screen.getByRole("button", { name: "启动测试" })).toBeDisabled();
});

it("matches the selected model to an offline tokenizer while allowing manual overrides", async () => {
  const base = "/pipeline/executor/settings/base_url";
  const key = "/pipeline/executor/settings/api_key";
  const model = "/pipeline/executor/settings/model";
  const tokenizer = "/pipeline/normalization/settings/tokenizer_path";
  const fetch = renderControl(
    { control_enabled: true, grafana_url: null },
    (url, request) => {
      if (url.pathname === "/api/control/config") {
        return Response.json({
          config: "nested/run.yaml",
          items: [],
          fields: {
            [base]: { required: true, kind: "STR", hint: "" },
            [key]: { required: false, kind: "STR", hint: "" },
            [model]: {
              required: false,
              kind: "STR",
              hint: "",
              modelDiscovery: { baseUrl: base, apiKey: key },
            },
            [tokenizer]: {
              required: true,
              kind: "STR",
              hint: "",
              choices: ["vendor/model-a", "vendor/model-b", "vendor/other"].map(
                (id) => ({ value: id, label: id }),
              ),
            },
          },
        });
      }
      if (url.pathname === "/api/control/models") {
        const { parameters } = JSON.parse(String(request?.body));
        return Response.json({
          models:
            parameters[key] === "single"
              ? ["vendor/model-a"]
              : ["vendor/model-a", "vendor/model-b"],
        });
      }
    },
  );
  await screen.findByRole("option", { name: "nested/run.yaml" });
  fireEvent.change(screen.getByRole("combobox", { name: "测试方法" }), {
    target: { value: "nested/run.yaml" },
  });
  fireEvent.change(await screen.findByLabelText("服务地址"), {
    target: { value: "http://inference:8000" },
  });
  fireEvent.change(screen.getByLabelText("API Key"), {
    target: { value: "single" },
  });
  const field = screen.getByLabelText("模型名称");
  const tokenizerField = screen.getByLabelText("Tokenizer", { exact: true });
  await waitFor(() => expect(field).toHaveValue("vendor/model-a"));
  expect(tokenizerField).toHaveValue("vendor/model-a");
  const selectOtherTokenizer = () => {
    fireEvent.change(tokenizerField, { target: { value: "other" } });
    fireEvent.keyDown(tokenizerField, { key: "ArrowDown" });
    fireEvent.keyDown(tokenizerField, { key: "Enter" });
    expect(tokenizerField).toHaveValue("vendor/other");
  };
  fireEvent.click(tokenizerField);
  fireEvent.click(screen.getByRole("option", { name: "vendor/other" }));
  expect(tokenizerField).toHaveValue("vendor/other");
  fireEvent.change(screen.getByLabelText("API Key"), {
    target: { value: "multi" },
  });
  await waitFor(() => expect(field).toHaveValue(""));
  expect(tokenizerField).toHaveValue("");
  await screen.findByText("找到 2 个模型");
  fireEvent.change(field, { target: { value: "model-b" } });
  expect(screen.queryByRole("option", { name: "vendor/model-a" })).toBeNull();
  fireEvent.click(screen.getByRole("option", { name: "vendor/model-b" }));
  expect(field).toHaveValue("vendor/model-b");
  expect(tokenizerField).toHaveValue("vendor/model-b");
  fireEvent.change(field, { target: { value: "vendor/model-b-alias" } });
  expect(tokenizerField).toHaveValue("");
  selectOtherTokenizer();
  fireEvent.change(screen.getByLabelText("API Key"), {
    target: { value: "single" },
  });
  await screen.findByText("找到 1 个模型");
  expect(field).toHaveValue("vendor/model-b-alias");
  expect(tokenizerField).toHaveValue("vendor/other");
  fireEvent.click(screen.getByRole("button", { name: "启动测试" }));
  await waitFor(() =>
    expect(posted(fetch, "/api/control/start")).toMatchObject({
      parameters: {
        [model]: "vendor/model-b-alias",
        [tokenizer]: "vendor/other",
      },
    }),
  );
});

it("submits edited target and load fields with model discovery when the model is blank", async () => {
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
      required: false,
      kind: "STR",
      hint: "留空时从 /v1/models 获取",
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
  fireEvent.change(screen.getByRole("combobox", { name: "测试方法" }), {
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
  expect(screen.getByLabelText("模型名称")).not.toBeRequired();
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
  fireEvent.change(screen.getByLabelText("模型名称"), {
    target: { value: " " },
  });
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
  fireEvent.change(screen.getByRole("combobox", { name: "测试方法" }), {
    target: { value: "nested/run.yaml" },
  });
  await waitFor(() =>
    expect(window.location.hash).toContain("config=nested%2Frun.yaml"),
  );
  await act(async () => {
    window.history.pushState(null, "", "#/control");
    window.dispatchEvent(new PopStateEvent("popstate"));
  });
  expect(screen.getByRole("combobox", { name: "测试方法" })).toHaveValue("");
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
  fireEvent.change(screen.getByRole("combobox", { name: "测试方法" }), {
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
    "无法启动测试",
    expect.objectContaining({
      id: vi.mocked(notify.loading).mock.results[0]?.value,
      description: "run.yaml：结果目录不可写，测试没有启动。",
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
  fireEvent.change(screen.getByRole("combobox", { name: "测试方法" }), {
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
  await waitFor(() =>
    expect(window.location.hash).toBe("#/runs/run-new?panel=scene"),
  );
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
  fireEvent.change(screen.getByRole("combobox", { name: "测试方法" }), {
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
  fireEvent.change(screen.getByRole("combobox", { name: "测试方法" }), {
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
  fireEvent.change(screen.getByRole("combobox", { name: "测试方法" }), {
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
