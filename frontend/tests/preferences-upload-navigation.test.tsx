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
import { Link, MemoryRouter, Route, Routes } from "react-router-dom";
import Preferences from "../src/pages/Preferences";

const { notify } = vi.hoisted(() => ({
  notify: {
    loading: vi.fn(
      (_title: string, options?: { id?: string | number }) =>
        options?.id ?? "upload-navigation",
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

function setup() {
  let complete!: (value: Response) => void;
  const upload = new Promise<Response>((resolve) => {
    complete = resolve;
  });
  const fetch = vi.fn(async (url: URL) =>
    url.pathname.endsWith("/upload")
      ? upload
      : url.pathname.endsWith("/scenario-source")
        ? response({ content: "name: sample", revision: "r1" })
        : response({ configs: ["uploaded.yaml"] }),
  );
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  clients.push(client);
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/settings?tab=scenarios"]}>
        <Link to="/away">离开设置</Link>
        <Link to="/settings?tab=scenarios">返回场景设置</Link>
        <Routes>
          <Route
            path="/settings"
            element={
              <Preferences
                settings={{ control_enabled: true, grafana_url: null }}
              />
            }
          />
          <Route path="/away" element={<p>其他页面</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { fetch, complete };
}

function selectFile(name = "uploaded.yaml") {
  const file = new File(["name: sample"], name, {
    type: "text/yaml",
  });
  Object.defineProperty(file, "text", {
    value: vi.fn(async () => "name: sample"),
  });
  fireEvent.change(screen.getByLabelText("场景 YAML"), {
    target: { files: [file] },
  });
}

function submitFile() {
  selectFile();
  fireEvent.submit(
    screen.getByRole("button", { name: "校验并上传" }).closest("form")!,
  );
}

function uploadCalls(fetch: ReturnType<typeof vi.fn>) {
  return fetch.mock.calls.filter(([url]) =>
    (url as URL).pathname.endsWith("/upload"),
  );
}

function leave(kind: "tab" | "route") {
  fireEvent.click(
    kind === "tab"
      ? screen.getByRole("tab", { name: "图表" })
      : screen.getByRole("link", { name: "离开设置" }),
  );
}

function returnToScenarios(kind: "tab" | "route") {
  fireEvent.click(
    kind === "tab"
      ? screen.getByRole("tab", { name: "场景管理" })
      : screen.getByRole("link", { name: "返回场景设置" }),
  );
}

it.each(["tab", "route"] as const)(
  "keeps the pending import protected after a %s round trip",
  async (kind) => {
    const { fetch, complete } = setup();
    submitFile();
    await waitFor(() => expect(uploadCalls(fetch)).toHaveLength(1));
    leave(kind);
    returnToScenarios(kind);
    const input = screen.getByLabelText("场景 YAML");
    expect(input).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "正在校验并上传…" }),
    ).toBeDisabled();
    expect(uploadCalls(fetch)).toHaveLength(1);
    await act(async () => complete(response({ config: "uploaded.yaml" })));
  },
);

it("keeps a failed import understandable after leaving and clears the old error when reselecting", async () => {
  const { fetch, complete } = setup();
  submitFile();
  await waitFor(() => expect(uploadCalls(fetch)).toHaveLength(1));
  leave("route");
  await act(async () =>
    complete(response({ error: "同名场景已存在，请重命名后上传。" }, 409)),
  );
  returnToScenarios("route");
  expect(await screen.findByRole("alert")).toHaveTextContent("同名场景已存在");
  expect(screen.getByRole("alert")).toHaveTextContent(
    "请重新选择该场景文件后重试上传。",
  );
  expect(screen.getByRole("button", { name: "校验并上传" })).toBeDisabled();
  selectFile("renamed.yaml");
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "校验并上传" })).toBeEnabled();
  expect(uploadCalls(fetch)).toHaveLength(1);
});

it("hides the previous import next step when a new file is selected", async () => {
  const { fetch, complete } = setup();
  submitFile();
  await waitFor(() => expect(uploadCalls(fetch)).toHaveLength(1));
  await act(async () => complete(response({ config: "uploaded.yaml" })));
  expect(
    await screen.findByRole("status", { name: "场景导入完成" }),
  ).toBeInTheDocument();
  selectFile("next.yaml");
  expect(
    screen.queryByRole("status", { name: "场景导入完成" }),
  ).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "校验并上传" })).toBeEnabled();
  expect(uploadCalls(fetch)).toHaveLength(1);
});

it.each(["tab", "route"] as const)(
  "restores the confirmed import and next step when returning after a %s change",
  async (kind) => {
    const { fetch, complete } = setup();
    submitFile();
    await waitFor(() => expect(uploadCalls(fetch)).toHaveLength(1));
    leave(kind);
    await act(async () => complete(response({ config: "uploaded.yaml" })));
    returnToScenarios(kind);
    expect(
      await screen.findByRole("status", { name: "场景导入完成" }),
    ).toHaveTextContent(
      "已导入 uploaded.yaml。返回首页，进入“开始测试”选择此场景。",
    );
    expect(notify.loading).toHaveBeenCalledTimes(1);
    expect(notify.success).toHaveBeenCalledTimes(1);
    expect(uploadCalls(fetch)).toHaveLength(1);
  },
);
