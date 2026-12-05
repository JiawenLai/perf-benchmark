import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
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
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import Preferences from "../src/pages/Preferences";
import type { DatasetRegistration } from "../src/DatasetRegistration";
import type { AdapterFields } from "../src/dataset-adapter-settings";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("keeps dataset registration unknown while its catalog is still loading", async () => {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  let finish!: (response: Response) => void;
  const pending = new Promise<Response>((resolve) => {
    finish = resolve;
  });
  vi.stubGlobal("fetch", (url: URL) =>
    url.pathname === "/api/control/datasets"
      ? pending
      : Promise.resolve(
          Response.json({
            root: "/datasets",
            writable: true,
            items: [{ name: "notes" }],
          }),
        ),
  );
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/settings?tab=datasets"]}>
        <Preferences settings={{ control_enabled: true, grafana_url: null }} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  try {
    expect(await screen.findByText("登记状态未知")).toBeVisible();
    expect(screen.getByRole("button", { name: "删除 notes" })).toBeEnabled();
    expect(screen.queryByText("未登记")).toBeNull();
    finish(
      Response.json({
        root: "/datasets",
        normalizations: [],
        normalization_fields: {},
        items: [],
      }),
    );
    expect(await screen.findByText("未登记")).toBeVisible();
    expect(screen.getByRole("button", { name: "删除 notes" })).toBeEnabled();
    fireEvent.change(screen.getByRole("textbox", { name: "显示名称" }), {
      target: { value: "notes" },
    });
    expect(screen.getByText("已有同名数据集，请更换名称。")).toBeVisible();
  } finally {
    client.clear();
  }
});

it("uploads dataset folders with their relative paths and confirms deletion in settings", async () => {
  let items: { name: string }[] = [];
  const requests: Upload[] = [];
  class Upload extends EventTarget {
    upload = new EventTarget();
    status = 200;
    responseText = JSON.stringify({ name: "openqa" });
    open = vi.fn();
    send = vi.fn((form: FormData) => {
      expect(JSON.parse(String(form.get("manifest")))).toEqual({
        name: "openqa",
        files: ["train/rows.jsonl", "test/rows.jsonl"],
      });
      expect(form.getAll("files")).toHaveLength(2);
    });
    constructor() {
      super();
      requests.push(this);
    }
  }
  vi.stubGlobal("XMLHttpRequest", Upload);
  const fetcher = vi.fn(async (value: URL, options?: RequestInit) => {
    const path = value.pathname;
    if (path === "/api/control/datasets") {
      return Response.json({
        root: "/workspace/datasets",
        normalizations: ["openqa"],
        normalization_fields: { openqa: {} },
        items: [],
      });
    }
    if (path.endsWith("/delete")) {
      expect(JSON.parse(String(options?.body))).toEqual({ name: "openqa" });
      items = [];
      return Response.json({ removed: true });
    }
    return Response.json({
      root: path.endsWith("/datasets")
        ? "/workspace/datasets"
        : "/workspace/tokenizer",
      writable: true,
      items,
    });
  });
  vi.stubGlobal("fetch", fetcher);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/settings?tab=datasets"]}>
        <Preferences settings={{ control_enabled: true, grafana_url: null }} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  try {
    expect(screen.getByRole("tab", { name: "数据集管理" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(await screen.findByText("/workspace/datasets")).toBeVisible();
    const files = ["train", "test"].map((split) => {
      const file = new File(["{}"], "rows.jsonl");
      Object.defineProperty(file, "webkitRelativePath", {
        value: `openqa/${split}/rows.jsonl`,
      });
      return file;
    });
    const picker = screen.getByRole("button", { name: "选择数据" });
    const input = screen.getByLabelText("本地资源");
    const openSystemPicker = vi.spyOn(input, "click");
    expect(screen.queryByRole("button", { name: /浏览文件/ })).toBeNull();
    fireEvent.click(picker);
    fireEvent.drop(picker, {
      dataTransfer: {
        types: ["Files"],
        files: [new File(["{}"], "one.jsonl")],
      },
    });
    expect(await screen.findByText(/已选择 1 个文件/)).toBeVisible();
    expect(picker).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(picker);
    fireEvent.click(screen.getByRole("button", { name: "浏览文件夹…" }));
    expect(input).toHaveAttribute("webkitdirectory");
    fireEvent.click(picker);
    fireEvent.click(screen.getByRole("button", { name: "浏览文件…" }));
    expect(input).not.toHaveAttribute("webkitdirectory");
    fireEvent.click(picker);
    fireEvent.click(screen.getByRole("button", { name: "浏览文件夹…" }));
    expect(openSystemPicker).toHaveBeenCalledTimes(3);
    fireEvent.change(input, {
      target: { files },
    });
    const name = screen.getByRole("textbox", { name: "显示名称" });
    expect(name).toBeRequired();
    expect(name).toHaveValue("");
    expect(screen.getByRole("button", { name: "上传数据集" })).toBeDisabled();
    fireEvent.change(name, { target: { value: "openqa" } });
    const nativeDialog = document.querySelector("dialog")!;
    nativeDialog.showModal = () => nativeDialog.setAttribute("open", "");
    nativeDialog.close = () => nativeDialog.removeAttribute("open");
    const clock = vi.spyOn(performance, "now").mockReturnValue(1000);
    fireEvent.click(screen.getByRole("button", { name: "上传数据集" }));
    await waitFor(() => expect(requests[0]?.send).toHaveBeenCalled());
    const request = requests[0];
    clock.mockReturnValue(3000);
    const loaded = 100 * 1024 * 1024;
    act(() =>
      request.upload.dispatchEvent(
        new ProgressEvent("progress", {
          loaded,
          total: loaded * 2,
          lengthComputable: true,
        }),
      ),
    );
    expect(
      await screen.findByRole("progressbar", { name: "上传进度" }),
    ).toHaveAttribute("value", "50");
    expect(screen.getByText(/50 MiB\/s/)).toBeVisible();
    expect(screen.getByText(/预计还需 2 秒/)).toBeVisible();
    act(() => request.upload.dispatchEvent(new ProgressEvent("load")));
    expect(await screen.findByText(/服务端正在校验并保存/)).toBeVisible();
    items = [{ name: "openqa" }];
    act(() => request.dispatchEvent(new ProgressEvent("load")));
    fireEvent.click(await screen.findByRole("button", { name: "删除 openqa" }));
    const dialog = screen.getByRole("dialog");
    expect(
      within(dialog).getByText("/workspace/datasets/openqa"),
    ).toBeVisible();
    expect(items).toEqual([{ name: "openqa" }]);
    fireEvent.click(within(dialog).getByRole("button", { name: "确认删除" }));
    expect(await screen.findByText("还没有数据集。")).toBeVisible();
    fireEvent.click(screen.getByRole("tab", { name: "Tokenizer 管理" }));
    expect(await screen.findByText("/workspace/tokenizer")).toBeVisible();
  } finally {
    client.clear();
  }
});

async function withDatasetRegistration(
  check: (items: DatasetRegistration[]) => Promise<void>,
  items: DatasetRegistration[] = [],
) {
  const root = "/deployment/datasets";
  const identity = { id: "stable-id", revision: "registration-version" };
  const fields: Record<string, AdapterFields> = {
    openqa: {},
    sharegpt: {},
    longbench_v1: {
      output_tokens: {
        kind: "integer",
        label: "输出 Token 数",
        help: "每条请求的目标输出长度。",
        required: true,
        min: 1,
        example: 256,
      },
    },
    mooncake_hf: {
      field_mapping: {
        kind: "mapping",
        label: "字段映射",
        help: "选择目标和原始字段。",
        choices: ["messages", "extra"],
      },
      filters: { kind: "filters", label: "记录过滤", help: "按文本精确比较。" },
    },
    codeforces: {
      split: {
        kind: "choice",
        label: "来源分区",
        help: "选择记录的分区。",
        choices: ["test", "train"],
        default: "test",
      },
      max_rows: {
        kind: "integer",
        label: "最多读取行数",
        help: "按顺序读取。",
        min: 1,
        nullable: true,
        requiredWhen: { key: "split", values: ["train"] },
      },
      include_io: {
        kind: "boolean",
        label: "附上输入输出说明",
        help: "将说明加入题面。",
        default: true,
      },
    },
  };
  const fetcher = vi.fn(async (url: URL, init?: RequestInit) => {
    if (url.pathname === "/api/control/datasets/save") {
      const body = JSON.parse(String(init?.body));
      const record = { ...body, ...identity };
      items.splice(0, items.length, record);
      return Response.json(record);
    }
    if (url.pathname === "/api/control/datasets") {
      return Response.json({
        root,
        normalizations: Object.keys(fields),
        normalization_fields: fields,
        items,
      });
    }
    return Response.json({
      root,
      writable: true,
      items: [
        { name: "openqa" },
        {
          name: "openqa-sample.jsonl",
          file: ".",
          format: "json",
        },
        { name: "saved", format: "saved" },
        { name: "unpartitioned", format: "saved", partitions: [] },
        { name: "only-test", format: "saved", partitions: ["test"] },
        {
          name: "two-partitions",
          format: "saved",
          partitions: ["validation", "train"],
        },
        { name: "uploaded", file: "questions.tsv", format: "csv" },
        { name: "wrapped.json", file: ".", format: "json" },
      ],
    });
  });
  vi.stubGlobal("fetch", fetcher);
  const prototype = HTMLDialogElement.prototype;
  const showModal = Object.getOwnPropertyDescriptor(prototype, "showModal");
  Object.defineProperty(prototype, "showModal", {
    configurable: true,
    value(this: HTMLDialogElement) {
      this.setAttribute("open", "");
    },
  });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/settings?tab=datasets"]}>
        <Preferences settings={{ control_enabled: true, grafana_url: null }} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  try {
    await check(items);
  } finally {
    client.clear();
    if (showModal) Object.defineProperty(prototype, "showModal", showModal);
    else Reflect.deleteProperty(prototype, "showModal");
  }
}

function chooseAdapter(dialog: ReturnType<typeof within>, name = "openqa") {
  fireEvent.change(dialog.getByRole("combobox", { name: "数据适配器" }), {
    target: { value: name },
  });
  fireEvent.click(
    within(
      dialog.getByRole("listbox", { name: "已安装的数据适配器" }),
    ).getByText(name, { exact: true }),
  );
}

it("registers a single file using its format without asking for paths, ranges or partitions", async () => {
  await withDatasetRegistration(async (items) => {
    const register = await screen.findByRole("button", {
      name: "登记 openqa-sample.jsonl",
    });
    expect(
      screen.queryByRole("button", { name: /登记 Hugging Face/ }),
    ).toBeNull();
    fireEvent.click(register);
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByText("JSON / JSONL")).toBeVisible();
    expect(dialog.getByLabelText("范围名称")).not.toBeVisible();
    expect(dialog.queryByLabelText("数据分区")).toBeNull();
    expect(dialog.queryByLabelText("文件或目录")).toBeNull();
    expect(dialog.queryByLabelText("默认范围")).toBeNull();
    chooseAdapter(dialog);
    fireEvent.click(dialog.getByText("更多设置"));
    expect(dialog.getByText("每行一条记录")).toBeVisible();
    expect(
      dialog.getByText("场景读取范围").closest("summary"),
    ).toHaveTextContent("main");
    expect(dialog.queryByText("适配器设置")).toBeNull();
    expect(dialog.getByLabelText("记录数组所在字段")).not.toBeVisible();
    fireEvent.click(dialog.getByRole("button", { name: "保存登记" }));
    await screen.findByRole("button", { name: "编辑登记 openqa-sample.jsonl" });
    expect(items[0]).toMatchObject({
      asset: "openqa-sample.jsonl",
      display_name: "openqa-sample.jsonl",
      normalization: { plugin: "openqa", settings: {} },
      default_source: "main",
      sources: { main: { dataset: "json", split: "train", data_files: "." } },
    });
  });
});

it("edits named file ranges and retains the selected default when saving the registration again", async () => {
  await withDatasetRegistration(async (items) => {
    fireEvent.click(await screen.findByRole("button", { name: "登记 openqa" }));
    const dialog = within(screen.getByRole("dialog"));
    fireEvent.change(dialog.getByLabelText("显示名称"), {
      target: { value: "团队问答" },
    });
    chooseAdapter(dialog);
    fireEvent.click(dialog.getByText("文件选择与更多设置"));
    fireEvent.click(dialog.getByText("场景读取范围"));
    fireEvent.click(dialog.getByRole("button", { name: "添加读取范围" }));
    const train = within(dialog.getByRole("group", { name: "读取范围 1" }));
    const test = within(dialog.getByRole("group", { name: "读取范围 2" }));
    fireEvent.change(train.getByLabelText("范围名称"), {
      target: { value: "train" },
    });
    fireEvent.change(train.getByLabelText("文件或目录"), {
      target: { value: "train/rows.jsonl" },
    });
    fireEvent.change(test.getByLabelText("范围名称"), {
      target: { value: "test" },
    });
    fireEvent.change(test.getByLabelText("文件或目录"), {
      target: { value: "test" },
    });
    fireEvent.click(test.getByLabelText("递归读取子目录"));
    fireEvent.click(test.getByLabelText("默认范围"));
    expect(test.queryByLabelText("数据分区")).toBeNull();
    fireEvent.click(dialog.getByRole("button", { name: "保存登记" }));
    const edit = await screen.findByRole("button", {
      name: "编辑登记 团队问答",
    });
    const expected = {
      default_source: "test",
      sources: {
        train: {
          dataset: "json",
          split: "train",
          data_files: "train/rows.jsonl",
        },
        test: {
          dataset: "json",
          split: "train",
          data_files: "test",
          recursive: true,
        },
      },
    };
    expect(items[0]).toMatchObject(expected);
    fireEvent.click(edit);
    const editor = within(screen.getByRole("dialog"));
    expect(editor.getByText(items[0].id)).toBeVisible();
    expect(
      within(editor.getByRole("group", { name: "读取范围 2" })).getByLabelText(
        "默认范围",
      ),
    ).toBeChecked();
    fireEvent.click(editor.getByRole("button", { name: "保存登记" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(items[0]).toMatchObject(expected);
  });
});

it("only offers a local partition for a saved Hugging Face dataset and clears it when switching to files", async () => {
  await withDatasetRegistration(async (items) => {
    fireEvent.click(await screen.findByRole("button", { name: "登记 saved" }));
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByLabelText("数据格式")).toHaveValue("saved");
    chooseAdapter(dialog);
    fireEvent.click(dialog.getByText("目录、分区与更多设置"));
    fireEvent.change(dialog.getByLabelText("数据分区"), {
      target: { value: "test" },
    });
    fireEvent.click(dialog.getByRole("button", { name: "保存登记" }));
    fireEvent.click(
      await screen.findByRole("button", { name: "编辑登记 saved" }),
    );
    expect(items[0].sources).toEqual({ main: { dataset: ".", split: "test" } });
    const editor = within(screen.getByRole("dialog"));
    fireEvent.change(editor.getByLabelText("数据格式"), {
      target: { value: "parquet" },
    });
    expect(editor.queryByLabelText("数据分区")).toBeNull();
    fireEvent.click(editor.getByRole("button", { name: "保存登记" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(items[0].sources).toEqual({
      main: { dataset: "parquet", split: "train", data_files: "." },
    });
  });
});

it.each([
  ["unpartitioned", "train"],
  ["only-test", "test"],
])(
  "reads %s without asking the user to name a partition",
  async (asset, split) => {
    await withDatasetRegistration(async (items) => {
      fireEvent.click(
        await screen.findByRole("button", { name: "登记 " + asset }),
      );
      const dialog = within(screen.getByRole("dialog"));
      fireEvent.click(dialog.getByText("文件选择与更多设置"));
      expect(dialog.queryByLabelText("数据分区")).toBeNull();
      chooseAdapter(dialog);
      fireEvent.click(dialog.getByRole("button", { name: "保存登记" }));
      await waitFor(() =>
        expect(items[0]?.sources).toEqual({ main: { dataset: ".", split } }),
      );
    });
  },
);

it("offers only the actual partitions of a saved DatasetDict", async () => {
  await withDatasetRegistration(async (items) => {
    fireEvent.click(
      await screen.findByRole("button", { name: "登记 two-partitions" }),
    );
    const dialog = within(screen.getByRole("dialog"));
    const partition = dialog.getByRole("combobox", { name: "数据分区" });
    expect(partition).toHaveValue("train");
    expect(
      within(partition)
        .getAllByRole("option")
        .map((option) => option.textContent),
    ).toEqual(["validation", "train"]);
    fireEvent.change(partition, { target: { value: "validation" } });
    chooseAdapter(dialog);
    fireEvent.click(dialog.getByRole("button", { name: "保存登记" }));
    await waitFor(() =>
      expect(items[0]?.sources.main.split).toBe("validation"),
    );
  });
});

it("uses the uploaded TSV file and its actual delimiter without asking for a path", async () => {
  await withDatasetRegistration(async (items) => {
    fireEvent.click(
      await screen.findByRole("button", { name: "登记 uploaded" }),
    );
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByText("questions.tsv")).toBeVisible();
    expect(dialog.queryByLabelText("文件或目录")).toBeNull();
    chooseAdapter(dialog);
    fireEvent.click(dialog.getByText("更多设置"));
    fireEvent.click(dialog.getByText("文件读取方式"));
    expect(dialog.getByLabelText("列分隔符")).toHaveValue("\t");
    fireEvent.change(dialog.getByLabelText("列分隔符"), {
      target: { value: "custom" },
    });
    fireEvent.change(dialog.getByLabelText("自定义分隔符"), {
      target: { value: "^" },
    });
    expect(dialog.getByText("^分隔")).toBeVisible();
    fireEvent.change(dialog.getByLabelText("列分隔符"), {
      target: { value: "\t" },
    });
    expect(dialog.queryByLabelText("自定义分隔符")).toBeNull();
    expect(dialog.queryByLabelText("记录数组所在字段")).toBeNull();
    fireEvent.change(dialog.getByLabelText("列名"), {
      target: { value: "question\nanswer\n" },
    });
    fireEvent.click(dialog.getByRole("button", { name: "保存登记" }));
    await waitFor(() =>
      expect(items[0]?.sources.main).toEqual({
        dataset: "csv",
        data_files: "questions.tsv",
        split: "train",
        load_kwargs: { delimiter: "\t", column_names: ["question", "answer"] },
      }),
    );
  });
});

it("round-trips a JSON record field, encoding and LongBench output length without leaking settings between adapters", async () => {
  await withDatasetRegistration(async (items) => {
    fireEvent.click(
      await screen.findByRole("button", { name: "登记 wrapped.json" }),
    );
    let dialog = within(screen.getByRole("dialog"));
    chooseAdapter(dialog, "longbench_v1");
    fireEvent.click(dialog.getByText("更多设置"));
    fireEvent.click(dialog.getByText("文件读取方式"));
    fireEvent.change(dialog.getByLabelText("记录数组所在字段"), {
      target: { value: "data" },
    });
    fireEvent.change(dialog.getByLabelText("文件编码"), {
      target: { value: "utf-8" },
    });
    fireEvent.change(dialog.getByLabelText("输出 Token 数"), {
      target: { value: "256" },
    });
    fireEvent.click(dialog.getByRole("button", { name: "保存登记" }));
    const edit = await screen.findByRole("button", {
      name: "编辑登记 wrapped.json",
    });
    expect(items[0].sources.main.load_kwargs).toEqual({
      field: "data",
      encoding: "utf-8",
    });
    expect(items[0].normalization).toEqual({
      plugin: "longbench_v1",
      settings: { output_tokens: 256 },
    });
    fireEvent.click(edit);
    dialog = within(screen.getByRole("dialog"));
    fireEvent.click(dialog.getByText("文件读取方式"));
    expect(dialog.getByLabelText("记录数组所在字段")).toHaveValue("data");
    expect(dialog.getByLabelText("输出 Token 数")).toHaveValue(256);
    chooseAdapter(dialog, "mooncake_hf");
    fireEvent.click(dialog.getByRole("button", { name: "添加映射" }));
    fireEvent.click(dialog.getByRole("button", { name: "保存登记" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent(
      "第 1 行需要选择目标字段",
    );
    chooseAdapter(dialog, "longbench_v1");
    expect(dialog.getByLabelText("输出 Token 数")).toHaveValue(256);
    chooseAdapter(dialog);
    expect(dialog.queryByText("适配器设置")).toBeNull();
    fireEvent.click(dialog.getByRole("button", { name: "保存登记" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(items[0].normalization).toEqual({ plugin: "openqa", settings: {} });
    expect(items[0].sources.main.load_kwargs).toEqual({
      field: "data",
      encoding: "utf-8",
    });
  });
});

it("shows previously saved unsupported settings until the user explicitly clears them", async () => {
  const record: DatasetRegistration = {
    id: "stable-id",
    revision: "registration-version",
    asset: "openqa-sample.jsonl",
    display_name: "旧登记",
    default_source: "main",
    sources: { main: { dataset: "json", split: "train", data_files: "." } },
    normalization: { plugin: "openqa", settings: { output_tokens: 256 } },
  };
  await withDatasetRegistration(
    async (items) => {
      fireEvent.click(
        await screen.findByRole("button", { name: "编辑登记 旧登记" }),
      );
      const dialog = within(screen.getByRole("dialog"));
      expect(
        dialog.getByText(
          /原登记中有当前适配器不支持的参数或取值.*output_tokens/,
        ),
      ).toBeVisible();
      fireEvent.click(dialog.getByRole("button", { name: "保存登记" }));
      expect(await dialog.findByRole("alert")).toHaveTextContent(
        "请先修改或清除",
      );
      expect(items[0].normalization.settings).toEqual({ output_tokens: 256 });
      fireEvent.click(dialog.getByRole("button", { name: "清除不支持的参数" }));
      expect(dialog.queryByRole("alert")).toBeNull();
      fireEvent.click(dialog.getByRole("button", { name: "保存登记" }));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      expect(items[0].normalization).toEqual({
        plugin: "openqa",
        settings: {},
      });
    },
    [record],
  );
});

it("round-trips structured settings for adapters with nested parameters", async () => {
  await withDatasetRegistration(async (items) => {
    fireEvent.click(
      await screen.findByRole("button", { name: "登记 openqa-sample.jsonl" }),
    );
    let dialog = within(screen.getByRole("dialog"));
    chooseAdapter(dialog, "mooncake_hf");
    function fill(label: string, value: string) {
      fireEvent.change(dialog.getByLabelText(label), { target: { value } });
    }
    fireEvent.click(dialog.getByRole("button", { name: "添加映射" }));
    fill("第 1 行目标字段", "messages");
    fill("第 1 行映射来源", "trace.messages");
    fireEvent.click(dialog.getByRole("button", { name: "添加映射" }));
    fill("第 2 行目标字段", "extra.");
    fill("第 2 行 extra 的字段名", "project");
    fill("第 2 行映射来源", "meta.project");
    fireEvent.click(dialog.getByRole("button", { name: "添加条件" }));
    fill("第 1 行过滤字段路径", "meta.task");
    fill("第 1 行匹配文本", "false");
    fireEvent.click(dialog.getByRole("button", { name: "添加条件" }));
    fill("第 2 行过滤字段路径", "meta.task");
    fireEvent.click(dialog.getByRole("button", { name: "保存登记" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent(
      "第 2 行的字段重复",
    );
    fireEvent.click(dialog.getByRole("button", { name: "移除第 2 行条件" }));
    const settings = {
      field_mapping: {
        messages: "trace.messages",
        "extra.project": "meta.project",
      },
      filters: { "meta.task": "false" },
    };
    fireEvent.click(dialog.getByRole("button", { name: "保存登记" }));
    fireEvent.click(
      await screen.findByRole("button", {
        name: "编辑登记 openqa-sample.jsonl",
      }),
    );
    dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByLabelText("第 1 行目标字段")).toHaveValue("messages");
    expect(dialog.getByLabelText("第 2 行 extra 的字段名")).toHaveValue(
      "project",
    );
    expect(dialog.getByLabelText("第 1 行匹配文本")).toHaveValue("false");
    fireEvent.click(screen.getByRole("button", { name: "保存登记" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(items[0].normalization).toEqual({ plugin: "mooncake_hf", settings });
  });
});

it("shows conditional requirements and saves an explicit false independently of inherited defaults", async () => {
  await withDatasetRegistration(async (items) => {
    fireEvent.click(
      await screen.findByRole("button", { name: "登记 wrapped.json" }),
    );
    const dialog = within(screen.getByRole("dialog"));
    chooseAdapter(dialog, "codeforces");
    const rows = dialog.getByRole("spinbutton", { name: "最多读取行数" });
    expect(rows).not.toHaveAccessibleDescription(/运行时必填/);
    const split = dialog.getByRole("combobox", { name: "来源分区" });
    expect(split).toHaveDisplayValue("自动（默认 test）");
    fireEvent.change(split, { target: { value: "train" } });
    expect(rows).toHaveAccessibleDescription(/运行时必填/);
    expect(rows).not.toBeRequired();
    fireEvent.change(split, { target: { value: "" } });
    fireEvent.change(dialog.getByLabelText("附上输入输出说明"), {
      target: { value: "false" },
    });
    fireEvent.click(dialog.getByRole("button", { name: "保存登记" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(items[0].normalization.settings).toEqual({ include_io: false });
  });
});

it("preserves a registered null until the user returns that parameter to the scenario", async () => {
  const record: DatasetRegistration = {
    id: "stable-id",
    revision: "registration-version",
    asset: "wrapped.json",
    display_name: "代码题",
    default_source: "main",
    sources: { main: { dataset: "json", split: "train", data_files: "." } },
    normalization: {
      plugin: "codeforces",
      settings: { max_rows: null, include_io: false },
    },
  };
  await withDatasetRegistration(
    async (items) => {
      const edit = () =>
        screen.findByRole("button", { name: "编辑登记 代码题" });
      fireEvent.click(await edit());
      expect(screen.getByLabelText("最多读取行数")).toHaveAttribute(
        "placeholder",
        "已登记为空值",
      );
      fireEvent.click(screen.getByRole("button", { name: "保存登记" }));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      expect(items[0].normalization.settings).toEqual({
        max_rows: null,
        include_io: false,
      });
      fireEvent.click(await edit());
      fireEvent.click(
        screen.getByRole("button", { name: "清除已存空值，改由场景提供" }),
      );
      fireEvent.click(screen.getByRole("button", { name: "保存登记" }));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      expect(items[0].normalization.settings).toEqual({ include_io: false });
    },
    [record],
  );
});
