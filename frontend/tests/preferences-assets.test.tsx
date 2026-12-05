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
    finish(Response.json({ root: "/datasets", normalizations: [], items: [] }));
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
    fireEvent.change(screen.getByLabelText("资源文件夹"), {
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
) {
  const root = "/deployment/datasets";
  const identity = { id: "stable-id", revision: "registration-version" };
  const items: DatasetRegistration[] = [];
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
        normalizations: ["openqa", "sharegpt"],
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

function chooseAdapter(dialog: ReturnType<typeof within>) {
  fireEvent.change(dialog.getByRole("combobox", { name: "数据适配器" }), {
    target: { value: "open" },
  });
  fireEvent.click(dialog.getByRole("option", { name: /^openqa\b/ }));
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
    fireEvent.click(dialog.getByRole("button", { name: "保存登记" }));
    await waitFor(() =>
      expect(items[0]?.sources.main).toEqual({
        dataset: "csv",
        data_files: "questions.tsv",
        split: "train",
        load_kwargs: { delimiter: "\t" },
      }),
    );
  });
});
