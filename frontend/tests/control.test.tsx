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
import type { Settings } from "../src/api";

const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.forEach((client) => client.clear());
  clients.length = 0;
  vi.unstubAllGlobals();
});

function renderControl(settings?: Settings) {
  const fetch = vi.fn(async (url: URL) => {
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
      return json({ id: "handle-new" });
    }
    if (String(url).endsWith("/api/control/cancel")) {
      return json({ cancel_requested: true });
    }
    return json({
      jobs: [
        {
          id: "handle-1",
          config: "nested/run.yaml",
          process_state: "running",
          run_id: null,
        },
        {
          id: "handle-2",
          config: "done.yaml",
          process_state: "exited",
          run_id: "run-2",
          exit_code: 0,
        },
      ],
    });
  });
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient({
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
  expect(screen.getByText(/无法在此启动或取消测试/)).toBeInTheDocument();
  expect(
    screen.getByText(/联系管理员添加测试配置并开放启动功能/),
  ).toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "启动测试" }),
  ).not.toBeInTheDocument();
  expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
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

it("posts the selected YAML and links #/runs only after run_id exists", async () => {
  const fetch = renderControl({
    control_enabled: true,
    grafana_url: null,
  });
  expect(screen.getByText(/关闭网页仍会继续运行/)).toBeInTheDocument();
  await screen.findByRole("option", { name: "nested/run.yaml" });
  expect(screen.getByText(/id 是进程句柄/)).not.toBeVisible();
  const result = screen.getByRole("link", { name: "查看测试结果" });
  expect(result).toHaveAttribute("href", "#/runs/run-2");
  expect(screen.getAllByRole("link", { name: "查看测试结果" })).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "取消测试" }));
  await waitFor(() =>
    expect(posted(fetch, "/api/control/cancel")).toEqual({ id: "handle-1" }),
  );
  fireEvent.change(screen.getByRole("combobox", { name: "测试配置" }), {
    target: { value: "nested/run.yaml" },
  });
  await screen.findByText("preview-model");
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "启动测试" })).toBeEnabled(),
  );
  fireEvent.click(screen.getByRole("button", { name: "启动测试" }));
  await screen.findByText(/启动请求已受理/);
  expect(posted(fetch, "/api/control/start")).toEqual({
    config: "nested/run.yaml",
  });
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
    if (path.endsWith("/api/control/jobs")) return json({ jobs: [] });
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
