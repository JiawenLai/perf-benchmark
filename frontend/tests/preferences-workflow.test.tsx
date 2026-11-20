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
import {
  MemoryRouter,
  Routes,
  Route,
  Link,
  useLocation,
  useNavigate,
} from "react-router-dom";
import Preferences from "../src/pages/Preferences";
import Control from "../src/pages/Control";
import {
  DEFAULT_DISPLAY,
  useDisplayPreferences,
} from "../src/display-preferences";

const { notify } = vi.hoisted(() => ({
  notify: {
    loading: vi.fn(() => "settings-upload"),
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
  vi.restoreAllMocks();
  vi.clearAllMocks();
  vi.unstubAllGlobals();
});

function Context() {
  const location = useLocation();
  const navigate = useNavigate();
  const { preferences } = useDisplayPreferences();
  return (
    <>
      <output aria-label="页面地址">
        {location.pathname + location.search}
      </output>
      <output aria-label="正式现场行数">{preferences.scene.rows}</output>
      <button onClick={() => navigate(-1)}>返回上一页</button>
      <Link to="/other">离开设置</Link>
      <Link to="/control?config=existing.yaml">进入启动页</Link>
      <Link to="/settings?tab=scenarios">进入场景设置</Link>
    </>
  );
}

function setup(
  path = "/settings",
  reply?: (url: URL) => Response | Promise<Response> | undefined,
) {
  const fetch = vi.fn(async (url: URL) => {
    const custom = reply?.(url);
    if (custom) return custom;
    if (url.pathname === "/api/control/jobs")
      return new Response(
        JSON.stringify({ jobs: [], total: 0, page: 1, page_size: 10 }),
      );
    if (url.pathname === "/api/control/config")
      return new Response(
        JSON.stringify({
          config: url.searchParams.get("name"),
          items: [{ field: "model", value: "preview-model" }],
        }),
      );
    return new Response(
      JSON.stringify(
        url.pathname.endsWith("/upload")
          ? { config: "uploaded.yaml" }
          : { configs: [] },
      ),
      { headers: { "Content-Type": "application/json" } },
    );
  });
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Context />
        <Routes>
          <Route
            path="/settings"
            element={
              <Preferences
                settings={{ control_enabled: true, grafana_url: null }}
              />
            }
          />
          <Route
            path="/control"
            element={
              <Control
                settings={{ control_enabled: true, grafana_url: null }}
              />
            }
          />
          <Route path="/other" element={<Link to="/settings">回到设置</Link>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return fetch;
}

it("opens the requested category and confirms the imported configuration with home guidance", async () => {
  setup("/settings?tab=scenarios");
  expect(screen.getByRole("tab", { name: "场景" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  const file = new File(["name: sample"], "uploaded.yaml", {
    type: "text/yaml",
  });
  Object.defineProperty(file, "text", { value: async () => "name: sample" });
  fireEvent.change(screen.getByLabelText("场景 YAML"), {
    target: { files: [file] },
  });
  fireEvent.click(screen.getByRole("button", { name: "校验并上传" }));
  expect(
    await screen.findByRole("status", { name: "场景导入完成" }),
  ).toHaveTextContent(
    "已导入 uploaded.yaml。返回首页，进入“开始测试”选择此场景。",
  );
});

it("keeps view and category in history and makes pending changes available across categories", () => {
  setup("/settings?tab=charts&view=results");
  expect(screen.getByRole("combobox", { name: "配置视图" })).toHaveValue(
    "results",
  );
  fireEvent.change(screen.getByRole("combobox", { name: "每页行数" }), {
    target: { value: "2" },
  });
  fireEvent.click(screen.getByRole("tab", { name: "场景" }));
  expect(screen.getByLabelText("页面地址")).toHaveTextContent("tab=scenarios");
  expect(screen.getByText("有未保存的调整")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "保存设置" })).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "返回上一页" }));
  expect(screen.getByRole("combobox", { name: "配置视图" })).toHaveValue(
    "results",
  );
  expect(screen.getByRole("combobox", { name: "每页行数" })).toHaveValue("2");
});

it("recovers drafts after leaving and reloading without applying them until explicit save", async () => {
  setup();
  fireEvent.change(screen.getByRole("combobox", { name: "每页行数" }), {
    target: { value: "1" },
  });
  expect(screen.getByLabelText("正式现场行数")).toHaveTextContent(
    String(DEFAULT_DISPLAY.scene.rows),
  );
  fireEvent.click(screen.getByRole("link", { name: "离开设置" }));
  fireEvent.click(screen.getByRole("link", { name: "回到设置" }));
  expect(screen.getByRole("combobox", { name: "每页行数" })).toHaveValue("1");
  cleanup();
  setup();
  expect(screen.getByRole("combobox", { name: "每页行数" })).toHaveValue("1");
  expect(screen.getByLabelText("正式现场行数")).toHaveTextContent(
    String(DEFAULT_DISPLAY.scene.rows),
  );
  expect(notify.success).not.toHaveBeenCalled();
  expect(notify.info).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "保存设置" }));
  await waitFor(() =>
    expect(screen.getByLabelText("正式现场行数")).toHaveTextContent("1"),
  );
  expect(screen.getByText("当前设置已应用")).toBeInTheDocument();
  expect(notify.success).toHaveBeenCalledWith("设置已保存", {
    id: expect.any(String),
    description: "本浏览器的运行监控与测试结果将使用此设置。",
  });
  expect(
    screen.queryByText("已保存。压测现场与测试结果将使用此设置。"),
  ).not.toBeInTheDocument();
  fireEvent.change(screen.getByRole("combobox", { name: "每页行数" }), {
    target: { value: "2" },
  });
  fireEvent.click(screen.getByRole("button", { name: "放弃调整" }));
  expect(notify.info).toHaveBeenCalledWith("已放弃调整", {
    id: expect.any(String),
    description: "已恢复为保存的设置。",
  });
  expect(screen.getByRole("combobox", { name: "每页行数" })).toHaveValue("1");
  cleanup();
  setup();
  expect(screen.getByRole("combobox", { name: "每页行数" })).toHaveValue("1");
});

it("retains a recoverable draft when the formal preference save fails", async () => {
  setup();
  fireEvent.change(screen.getByRole("combobox", { name: "每页行数" }), {
    target: { value: "1" },
  });
  const setItem = Storage.prototype.setItem;
  const storageFailure = vi
    .spyOn(Storage.prototype, "setItem")
    .mockImplementation(function (this: Storage, key, value) {
      if (this === localStorage) throw new Error("blocked");
      setItem.call(this, key, value);
    });
  fireEvent.click(screen.getByRole("button", { name: "保存设置" }));
  expect(screen.getByRole("alert")).toHaveTextContent("设置未保存，草稿已保留");
  expect(screen.getByRole("alert")).not.toHaveTextContent("结果服务");
  expect(screen.getByText(/浏览器无法保存设置/)).toBeInTheDocument();
  expect(notify.error).toHaveBeenCalledWith("设置保存失败", {
    id: expect.any(String),
    description: "浏览器无法保存设置，请检查存储权限后重试。",
  });
  expect(notify.success).not.toHaveBeenCalled();
  expect(screen.getByText("有未保存的调整")).toBeInTheDocument();
  cleanup();
  setup();
  expect(screen.getByRole("combobox", { name: "每页行数" })).toHaveValue("1");
  expect(screen.getByLabelText("正式现场行数")).toHaveTextContent(
    String(DEFAULT_DISPLAY.scene.rows),
  );
  storageFailure.mockRestore();
  fireEvent.click(screen.getByRole("button", { name: "保存设置" }));
  expect(screen.getByLabelText("正式现场行数")).toHaveTextContent("1");
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(notify.success).toHaveBeenCalledWith("设置已保存", {
    id: expect.any(String),
    description: "本浏览器的运行监控与测试结果将使用此设置。",
  });
});

it("announces defaults as a draft and applies them only after an explicit save", () => {
  localStorage.setItem(
    "perf-benchmark.display.v1",
    JSON.stringify({
      ...DEFAULT_DISPLAY,
      scene: { ...DEFAULT_DISPLAY.scene, rows: 1 },
    }),
  );
  setup();
  fireEvent.click(screen.getByRole("button", { name: "使用推荐配置" }));
  expect(screen.getByRole("combobox", { name: "每页行数" })).toHaveValue(
    String(DEFAULT_DISPLAY.scene.rows),
  );
  expect(screen.getByLabelText("正式现场行数")).toHaveTextContent("1");
  expect(notify.info).toHaveBeenCalledWith("推荐配置已填入草稿", {
    id: expect.any(String),
    description: "仅调整运行监控，保存设置后应用。",
  });
  expect(notify.success).not.toHaveBeenCalled();
  expect(screen.getByRole("button", { name: "保存设置" })).toBeEnabled();
});

it("replaces the existing notification when preferences are saved again", () => {
  setup();
  for (const rows of ["1", "2"]) {
    fireEvent.change(screen.getByRole("combobox", { name: "每页行数" }), {
      target: { value: rows },
    });
    fireEvent.click(screen.getByRole("button", { name: "保存设置" }));
    expect(screen.getByLabelText("正式现场行数")).toHaveTextContent(rows);
  }
  const ids = notify.success.mock.calls.map(([, options]) => options?.id);
  expect(ids).toHaveLength(2);
  expect(ids[0]).toEqual(expect.any(String));
  expect(ids[1]).toBe(ids[0]);
});

it("identifies page-only recovery when both formal and draft storage are unavailable", () => {
  setup();
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("blocked");
  });
  fireEvent.change(screen.getByRole("combobox", { name: "每页行数" }), {
    target: { value: "1" },
  });
  fireEvent.click(screen.getByRole("button", { name: "保存设置" }));
  expect(screen.getByRole("alert")).toHaveTextContent(
    "设置未保存，当前调整仍保留在本页",
  );
  expect(screen.getByRole("alert")).not.toHaveTextContent("草稿已保留");
  expect(screen.getByRole("combobox", { name: "每页行数" })).toHaveValue("1");
  expect(
    screen.getByText("浏览器无法保留草稿，离开或刷新前请保存设置。"),
  ).toBeInTheDocument();
});

it.each(["/settings?tab=scenarios", "/control?config=existing.yaml"])(
  "shares a pending upload across settings and start routes from %s without stale selection",
  async (path) => {
    let complete!: (response: Response) => void;
    const fetch = setup(path, (url) =>
      url.pathname === "/api/control/upload"
        ? new Promise<Response>((resolve) => {
            complete = resolve;
          })
        : undefined,
    );
    const file = new File(["name: sample"], "uploaded.yaml");
    Object.defineProperty(file, "text", { value: async () => "name: sample" });
    fireEvent.change(screen.getByLabelText("场景 YAML"), {
      target: { files: [file] },
    });
    fireEvent.submit(
      screen.getByRole("button", { name: "校验并上传" }).closest("form")!,
    );
    await waitFor(() =>
      expect(
        fetch.mock.calls.filter(
          ([url]) => url.pathname === "/api/control/upload",
        ),
      ).toHaveLength(1),
    );
    const toControl = path.startsWith("/settings");
    fireEvent.click(
      screen.getByRole("link", {
        name: toControl ? "进入启动页" : "进入场景设置",
      }),
    );
    expect(screen.getByLabelText("场景 YAML")).toBeDisabled();
    expect(screen.getByText(/正在等待场景导入确认/)).toHaveTextContent(
      "uploaded.yaml",
    );
    fireEvent.submit(
      screen.getByRole("button", { name: "正在校验并上传…" }).closest("form")!,
    );
    await act(async () =>
      complete(new Response(JSON.stringify({ config: "uploaded.yaml" }))),
    );
    await waitFor(() =>
      expect(screen.getByLabelText("场景 YAML")).toBeEnabled(),
    );
    expect(
      fetch.mock.calls.filter(
        ([url]) => url.pathname === "/api/control/upload",
      ),
    ).toHaveLength(1);
    expect(
      fetch.mock.calls.filter(([url]) => url.pathname === "/api/control/start"),
    ).toHaveLength(0);
    if (toControl) {
      expect(screen.getByRole("combobox", { name: "测试配置" })).toHaveValue(
        "existing.yaml",
      );
      expect(screen.getByLabelText("页面地址")).toHaveTextContent(
        "/control?config=existing.yaml",
      );
      fireEvent.click(screen.getByRole("button", { name: "使用此场景" }));
      await waitFor(() =>
        expect(screen.getByRole("combobox", { name: "测试配置" })).toHaveValue(
          "uploaded.yaml",
        ),
      );
    } else {
      expect(
        screen.getByRole("status", { name: "场景导入完成" }),
      ).toHaveTextContent(
        "已导入 uploaded.yaml。返回首页，进入“开始测试”选择此场景。",
      );
    }
  },
);

it("starts with six explained monitoring metrics and previews their actual units and statistics", () => {
  setup();
  expect(screen.getByRole("option", { name: "运行监控" })).toBeInTheDocument();
  expect(
    screen.getByText(/两个视图独立配置，只保存在本浏览器/),
  ).toBeInTheDocument();
  const preview = within(
    screen.getByRole("complementary", { name: "图表布局预览" }),
  );
  expect(preview.getAllByRole("figure")).toHaveLength(6);
  expect(preview.getByText("首个输出耗时（TTFT）")).toBeInTheDocument();
  expect(preview.getByText("输出 token 数")).toBeInTheDocument();
  expect(preview.getAllByText(/ms/)).toHaveLength(4);
  expect(preview.getAllByText(/^token/)).toHaveLength(2);
  expect(preview.getAllByText(/均值.*P90/)).toHaveLength(6);
  expect(preview.getByText(/不包含测试数据/)).toBeInTheDocument();
  expect(screen.getByText(/90% 的样本不超过它/)).toBeInTheDocument();
  expect(screen.getByText("其他指标").closest("details")).not.toHaveAttribute(
    "open",
  );
  expect(
    screen.getByRole("checkbox", { name: "首个输出耗时（TTFT）" }),
  ).toBeChecked();
  expect(screen.getByRole("button", { name: "保存设置" })).toBeDisabled();
});

it.each([
  { statistics: ["hm"], displayed: "均值" },
  { statistics: ["hm", "p90"], displayed: "P90" },
])(
  "previews effective common-metric statistics for $statistics",
  ({ statistics, displayed }) => {
    localStorage.setItem(
      "perf-benchmark.display.v1",
      JSON.stringify({
        ...DEFAULT_DISPLAY,
        scene: { ...DEFAULT_DISPLAY.scene, statistics },
      }),
    );
    setup();
    const preview = within(
      screen.getByRole("complementary", { name: "图表布局预览" }),
    );
    const figures = preview.getAllByRole("figure");
    expect(figures).toHaveLength(6);
    for (const figure of figures) {
      expect(figure).toHaveTextContent(displayed);
      expect(figure).not.toHaveTextContent("调和平均值");
    }
    expect(screen.getByRole("checkbox", { name: /调和平均值/ })).toBeChecked();
    expect(screen.getByRole("button", { name: "保存设置" })).toBeDisabled();
  },
);

it("recovers empty selections with recommendations without modifying the other view or saving early", () => {
  const results = {
    ...DEFAULT_DISPLAY.results,
    rows: 1,
    columns: 1,
    metrics: ["ttft"],
  };
  localStorage.setItem(
    "perf-benchmark.display.v1",
    JSON.stringify({
      scene: { ...DEFAULT_DISPLAY.scene, charts: [], metrics: [] },
      results,
    }),
  );
  setup();
  expect(
    screen.getByText(/未选择图表，保存后当前视图将隐藏所有图表/),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "使用推荐配置" }));
  expect(screen.getByRole("checkbox", { name: "指标曲线" })).toBeChecked();
  expect(screen.getByRole("checkbox", { name: "输入 token 数" })).toBeChecked();
  expect(
    JSON.parse(localStorage.getItem("perf-benchmark.display.v1")!).scene
      .metrics,
  ).toEqual([]);
  fireEvent.change(screen.getByRole("combobox", { name: "配置视图" }), {
    target: { value: "results" },
  });
  expect(screen.getByRole("combobox", { name: "每页行数" })).toHaveValue("1");
  expect(
    screen.getByRole("checkbox", { name: "输入 token 数" }),
  ).not.toBeChecked();
  fireEvent.click(screen.getByRole("button", { name: "保存设置" }));
  const saved = JSON.parse(localStorage.getItem("perf-benchmark.display.v1")!);
  expect(saved.results).toEqual(results);
  expect(saved.scene).toEqual(DEFAULT_DISPLAY.scene);
});

it("keeps at least one statistic and lets hidden metric curves be restored in place", () => {
  setup();
  fireEvent.click(screen.getByRole("checkbox", { name: /P90/ }));
  expect(screen.getByRole("checkbox", { name: "算术平均值" })).toBeDisabled();
  fireEvent.click(screen.getByRole("checkbox", { name: "指标曲线" }));
  expect(screen.getByText(/指标曲线已隐藏/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "显示指标曲线" }));
  expect(screen.getByRole("checkbox", { name: "指标曲线" })).toBeChecked();
  expect(screen.queryByText(/指标曲线已隐藏/)).not.toBeInTheDocument();
});
