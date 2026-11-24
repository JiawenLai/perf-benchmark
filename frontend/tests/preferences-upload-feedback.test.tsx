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
import { MemoryRouter } from "react-router-dom";
import Preferences from "../src/pages/Preferences";

const { notify } = vi.hoisted(() => ({
  notify: {
    loading: vi.fn(
      (_title: string, options?: { id?: string | number }) =>
        options?.id ?? "settings-upload",
    ),
    success: vi.fn(),
    error: vi.fn(),
    info: vi.fn(),
  },
}));
vi.mock("../src/operation-feedback", () => ({ notify }));

const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.forEach((client) => client.clear());
  clients.length = 0;
  localStorage.clear();
  sessionStorage.clear();
  vi.clearAllMocks();
  vi.unstubAllGlobals();
});

function response(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function setup(upload: Promise<Response>, catalogFailure = false) {
  let catalogReads = 0;
  const fetch = vi.fn(async (url: URL) => {
    if (url.pathname.endsWith("/upload")) return upload;
    catalogReads += 1;
    if (catalogFailure && catalogReads > 1)
      return response({ error: "场景列表暂不可用" }, 503);
    return response({ configs: [] });
  });
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/settings?tab=scenarios"]}>
        <Preferences settings={{ control_enabled: true, grafana_url: null }} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return fetch;
}

function selectFile(name = "uploaded.yaml", content = "name: sample") {
  const file = new File([content], name, { type: "text/yaml" });
  Object.defineProperty(file, "text", { value: vi.fn(async () => content) });
  fireEvent.change(screen.getByLabelText("场景 YAML"), {
    target: { files: [file] },
  });
  return file;
}

it("updates one loading notification only after the server confirms import and keeps the next-step link", async () => {
  let complete!: (value: Response) => void;
  const fetch = setup(
    new Promise((resolve) => {
      complete = resolve;
    }),
    true,
  );
  await screen.findByText("还没有场景，上传一个 YAML 开始。");
  selectFile();
  const form = screen
    .getByRole("button", { name: "校验并上传" })
    .closest("form")!;
  act(() => {
    fireEvent.submit(form);
    fireEvent.submit(form);
  });
  expect(notify.loading).toHaveBeenCalledTimes(1);
  expect(notify.loading).toHaveBeenCalledWith("正在校验并上传场景…", {
    id: expect.any(String),
  });
  expect(notify.success).not.toHaveBeenCalled();
  expect(
    screen.queryByRole("status", { name: "场景导入完成" }),
  ).not.toBeInTheDocument();
  expect(
    screen.getByRole("button", { name: "正在校验并上传…" }),
  ).toBeDisabled();
  await waitFor(() =>
    expect(
      fetch.mock.calls.filter(([url]) => url.pathname.endsWith("/upload")),
    ).toHaveLength(1),
  );
  await act(async () => {
    complete(response({ config: "uploaded.yaml" }));
  });
  expect(
    await screen.findByRole("status", { name: "场景导入完成" }),
  ).toHaveTextContent(
    "已导入 uploaded.yaml。返回首页，进入“开始测试”选择此场景。",
  );
  expect(notify.success).toHaveBeenCalledWith("场景已导入", {
    id: notify.loading.mock.lastCall?.[1]?.id,
    description: "uploaded.yaml 已加入可用场景。",
  });
  expect(screen.queryByText("已导入 uploaded.yaml。")).not.toBeInTheDocument();
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "场景列表暂不可用",
  );
  expect(notify.error).not.toHaveBeenCalled();
});

it("updates the loading notification on server rejection and retains the file and persistent error for retry", async () => {
  setup(
    Promise.resolve(
      response({ error: "同名场景已存在，请重命名文件后上传。" }, 409),
    ),
  );
  selectFile();
  fireEvent.click(screen.getByRole("button", { name: "校验并上传" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("同名场景已存在");
  expect(screen.getByRole("alert")).toHaveTextContent(
    "场景导入遇到问题，请核对后重试。",
  );
  expect(screen.getByRole("alert")).not.toHaveTextContent(
    "测试结果的身份有冲突",
  );
  expect(notify.error).toHaveBeenCalledWith("场景上传失败", {
    id: notify.loading.mock.lastCall?.[1]?.id,
    description: expect.stringContaining("同名场景已存在"),
  });
  expect(notify.success).not.toHaveBeenCalled();
  expect(screen.getByRole("button", { name: "校验并上传" })).toBeEnabled();
  expect(
    screen.queryByRole("status", { name: "场景导入完成" }),
  ).not.toBeInTheDocument();
});

it("replaces the failed upload notification with the retry progress and final success", async () => {
  const fetch = setup(
    Promise.resolve(response({ error: "临时上传失败" }, 500)),
  );
  selectFile();
  fireEvent.click(screen.getByRole("button", { name: "校验并上传" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("临时上传失败");
  const id = notify.loading.mock.lastCall?.[1]?.id;
  expect(id).toEqual(expect.any(String));
  expect(notify.error).toHaveBeenLastCalledWith("场景上传失败", {
    id,
    description: expect.stringContaining("临时上传失败"),
  });
  fetch.mockImplementation(async (url: URL) => {
    if (url.pathname.endsWith("/upload"))
      return response({ config: "uploaded.yaml" });
    if (url.pathname.endsWith("/scenario-source"))
      return response({ content: "name: sample", revision: "r1" });
    return response({ configs: ["uploaded.yaml"] });
  });
  fireEvent.click(screen.getByRole("button", { name: "校验并上传" }));
  expect(notify.loading).toHaveBeenLastCalledWith("正在校验并上传场景…", {
    id,
  });
  expect(
    await screen.findByRole("status", { name: "场景导入完成" }),
  ).toHaveTextContent(
    "已导入 uploaded.yaml。返回首页，进入“开始测试”选择此场景。",
  );
  expect(notify.success).toHaveBeenLastCalledWith("场景已导入", {
    id,
    description: "uploaded.yaml 已加入可用场景。",
  });
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it.each([
  { name: "sample.txt", size: 10 },
  { name: "empty.yaml", size: 0 },
  { name: "large.yaml", size: 262145 },
])(
  "keeps invalid file $name inline without starting an operation notification",
  ({ name, size }) => {
    const fetch = setup(Promise.resolve(response({ config: "uploaded.yaml" })));
    const file = new File(["sample"], name, { type: "text/yaml" });
    Object.defineProperty(file, "size", { value: size });
    fireEvent.change(screen.getByLabelText("场景 YAML"), {
      target: { files: [file] },
    });
    fireEvent.click(screen.getByRole("button", { name: "校验并上传" }));
    expect(screen.getByRole("alert")).toHaveTextContent(
      "请选择非空的 .yaml 或 .yml 文件，最大 256 KB。",
    );
    expect(notify.loading).not.toHaveBeenCalled();
    expect(notify.error).not.toHaveBeenCalled();
    expect(notify.success).not.toHaveBeenCalled();
    expect(
      fetch.mock.calls.filter(([url]) => url.pathname.endsWith("/upload")),
    ).toHaveLength(0);
  },
);
