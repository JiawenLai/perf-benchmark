import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import RunDetail from "../src/pages/RunDetail";

const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.unstubAllGlobals();
});

function app(extra = "", range = "&from=100&to=300") {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: URL) => {
      const items =
        url.pathname === "/api/runs/run"
          ? [
              {
                name: "测试一",
                status: "succeeded",
                run_url: "/d/perf-run?var-run=run",
                start_ms: 100,
                end_ms: 400,
              },
            ]
          : url.pathname.endsWith("/trials")
            ? [{ trial_id: "trial-a", name: "轮次一" }]
            : [];
      return new Response(JSON.stringify({ items }));
    }),
  );
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  clients.push(client);
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter
        initialEntries={[
          `/runs/run/diagnostics?trial=trial-a${range}&return_to=%2Fruns%3Fstatus%3Dfailed%26offset%3D50${extra}`,
        ]}
      >
        <Routes>
          <Route
            path="/runs/:runId/diagnostics"
            element={
              <RunDetail
                kind="diagnostics"
                settings={{
                  control_enabled: false,
                  grafana_url: "https://host/grafana",
                }}
              />
            }
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("diagnostic workflow", () => {
  it("shows the effective Explore source range instead of the complete Run range when filters have no explicit bounds", async () => {
    const source =
      "/explore?" +
      new URLSearchParams({
        panes: JSON.stringify({
          workbench: {
            datasource: "tempo",
            queries: [{ query: "request-trace" }],
            range: { from: "150", to: "175" },
          },
        }),
      });
    const view = app(`&source=${encodeURIComponent(source)}`, "");
    await screen.findByRole("link", { name: "打开完整 Grafana 看板 ↗" });
    const frame = new URL(view.container.querySelector("iframe")!.src);
    expect(
      JSON.parse(frame.searchParams.get("panes")!).workbench.range,
    ).toEqual({ from: "150", to: "175" });
    const scope = screen.getByRole("region", { name: "当前排查范围" });
    expect(scope).toHaveTextContent("150 → 175");
    expect(scope).not.toHaveTextContent("100 → 400");
  });

  it("shows explicit dashboard bounds and uses the Run range for default native resources", async () => {
    const view = app("&source=%2Fd%2Fperf-run%3Ffrom%3D160%26to%3D180", "");
    await screen.findByRole("link", { name: "打开完整 Grafana 看板 ↗" });
    expect(
      screen.getByRole("region", { name: "当前排查范围" }),
    ).toHaveTextContent("160 → 180");
    view.unmount();
    app("", "");
    await screen.findByRole("link", { name: "打开完整 Grafana 看板 ↗" });
    const scope = screen.getByRole("region", { name: "当前排查范围" });
    expect(scope).toHaveTextContent("100 → 400");
    expect(scope).not.toHaveTextContent("看板默认开始 → 看板默认结束");
    expect(
      screen.getByRole("region", { name: "资源监控说明" }),
    ).toHaveTextContent("推理服务资源趋势");
  });

  it("preserves a supplied diagnostic source without presenting it as the complete dashboard", async () => {
    const view = app("&source=%2Fd%2Fperf-run%3FviewPanel%3D95");
    await waitFor(() =>
      expect(view.container.querySelector("iframe")).not.toBeNull(),
    );
    expect(
      new URL(view.container.querySelector("iframe")!.src).searchParams.get(
        "viewPanel",
      ),
    ).toBe("95");
    const direction = screen.getByRole("region", { name: "排查方向说明" });
    expect(
      within(direction).getByRole("heading", { name: "所选诊断入口" }),
    ).toBeVisible();
    expect(direction).not.toHaveTextContent("下方显示完整看板");
    const full = new URL(
      (
        await screen.findByRole("link", { name: "打开完整 Grafana 看板 ↗" })
      ).getAttribute("href")!,
    );
    expect(full.searchParams.has("viewPanel")).toBe(false);
  });

  it("explains the selected resource direction while keeping a truthful complete dashboard and all scoped entries", async () => {
    const view = app();
    await screen.findByRole("link", { name: "打开完整 Grafana 看板 ↗" });
    expect(view.container.querySelector("iframe")).toBeNull();
    const scope = screen.getByRole("region", { name: "当前排查范围" });
    expect(scope).toHaveTextContent("测试一");
    expect(scope).toHaveTextContent("轮次一");
    expect(scope).toHaveTextContent("100 → 300");
    expect(scope).toHaveTextContent("Run：run");
    expect(scope).toHaveTextContent("Trial：trial-a");
    const direction = screen.getByRole("region", { name: "资源监控说明" });
    expect(direction).toHaveTextContent("推理服务");
    fireEvent.click(screen.getByText("高级诊断：完整 Grafana 看板"));
    await waitFor(() =>
      expect(view.container.querySelector("iframe")).not.toBeNull(),
    );
    const initial = new URL(view.container.querySelector("iframe")!.src);
    const categories = screen.getByRole("navigation", { name: "诊断分类" });
    fireEvent.click(within(categories).getByRole("link", { name: "GPU" }));
    expect(direction).toHaveTextContent("GPU资源趋势");
    expect(view.container.querySelector("iframe")).toBeNull();
    fireEvent.click(screen.getByText("高级诊断：完整 Grafana 看板"));
    await waitFor(() =>
      expect(view.container.querySelector("iframe")).not.toBeNull(),
    );
    const gpu = new URL(view.container.querySelector("iframe")!.src);
    expect(gpu.href).toBe(initial.href);
    expect(gpu.searchParams.has("viewPanel")).toBe(false);
    const full = new URL(
      screen
        .getByRole("link", { name: "打开完整 Grafana 看板 ↗" })
        .getAttribute("href")!,
    );
    expect(Object.fromEntries(full.searchParams)).toMatchObject({
      "var-run": "run",
      "var-trial": "trial-a",
      from: "100",
      to: "300",
    });
    expect(full.searchParams.has("viewPanel")).toBe(false);
    expect(
      within(categories)
        .getAllByRole("link")
        .map((link) => link.textContent),
    ).toEqual(["推理服务", "GPU", "工具自身", "日志", "CPU 分析"]);
    fireEvent.click(within(categories).getByRole("link", { name: "日志" }));
    expect(
      new URL(view.container.querySelector("iframe")!.src).searchParams.get(
        "viewPanel",
      ),
    ).toBe("95");
    expect(screen.getByRole("link", { name: "返回测试列表" })).toHaveAttribute(
      "href",
      "/runs?status=failed&offset=50",
    );
    for (const link of within(
      screen.getByRole("navigation", { name: "任务页面" }),
    ).getAllByRole("link")) {
      expect(
        new URLSearchParams(link.getAttribute("href")!.split("?")[1]).get(
          "return_to",
        ),
      ).toBe("/runs?status=failed&offset=50");
    }
  });
});
