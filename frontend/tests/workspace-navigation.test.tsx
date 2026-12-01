import { afterEach, describe, expect, it } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { Link, MemoryRouter, useLocation } from "react-router-dom";
import WorkbenchShell from "../src/platform/WorkbenchShell";

afterEach(() => {
  cleanup();
  sessionStorage.clear();
});

function Workspace() {
  const location = useLocation();
  return (
    <WorkbenchShell focused={location.pathname.startsWith("/runs/")}>
      <output aria-label="当前地址">
        {location.pathname + location.search}
      </output>
      <Link to="/runs/task/results?trial=t">打开测试任务</Link>
    </WorkbenchShell>
  );
}

describe("workspace navigation", () => {
  it.each([
    "/runs",
    "/control",
    "/compare",
    "/settings",
    "/runs/task",
    "/runs/task/results",
    "/runs/task/requests?trial=t&offset=50",
    "/runs/task/trace",
    "/runs/task/diagnostics",
  ])("returns %s directly to the homepage", (path) => {
    render(
      <MemoryRouter initialEntries={[path]}>
        <Workspace />
      </MemoryRouter>,
    );
    const task = path.startsWith("/runs/");
    const back = screen.getByRole("link", {
      name: task ? "返回任务中心" : "返回首页",
    });
    expect(back).toHaveTextContent(task ? "返回任务中心" : "返回首页");
    expect(back).toHaveAttribute("href", task ? "/runs" : "/dashboard");
    fireEvent.click(back);
    expect(screen.getByLabelText("当前地址")).toHaveTextContent(
      task ? /^\/runs$/ : /^\/dashboard$/,
    );
  });

  it.each([
    "/runs?search=model&status=failed&page=3",
    "https://outside.example/runs",
    "//outside.example/runs",
    "/settings",
  ])(
    "keeps the homepage destination regardless of query destination: %s",
    (destination) => {
      render(
        <MemoryRouter
          initialEntries={[
            `/runs/task?${new URLSearchParams({ destination })}`,
          ]}
        >
          <Workspace />
        </MemoryRouter>,
      );
      expect(
        screen.getByRole("link", { name: "返回任务中心" }),
      ).toHaveAttribute("href", "/runs");
    },
  );

  it("returns a scoped request page to the homepage without task query parameters", () => {
    render(
      <MemoryRouter
        initialEntries={[
          `/runs/task/requests?${new URLSearchParams({ trial: "t", offset: "50" })}`,
        ]}
      >
        <Workspace />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole("link", { name: "返回任务中心" }));
    expect(screen.getByLabelText("当前地址")).toHaveTextContent(/^\/runs$/);
  });

  it("restores the previously visited task list filters and page", () => {
    const list = "/runs?search=openqa&status=failed&page=3";
    render(
      <MemoryRouter initialEntries={[list]}>
        <Workspace />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole("link", { name: "打开测试任务" }));
    const back = screen.getByRole("link", { name: "返回任务中心" });
    expect(back).toHaveAttribute("href", list);
    fireEvent.click(back);
    expect(screen.getByLabelText("当前地址")).toHaveTextContent(list);
  });

  it("returns from monitor settings to the task's selected trial and resource section", () => {
    const source = "/runs/task/diagnostics?section=gpu&trial=t";
    render(
      <MemoryRouter
        initialEntries={[
          {
            pathname: "/settings",
            search: "?tab=monitoring",
            state: { monitorReturn: source },
          },
        ]}
      >
        <Workspace />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole("link", { name: "返回任务监控" }));
    expect(screen.getByLabelText("当前地址")).toHaveTextContent(source);
  });

  it.each([
    ["/runs/task?panel=scene&trial=t", "返回压测现场"],
    ["/runs/task?trial=t&panel=results", "返回测试结果"],
    ["/runs/task/results?trial=t", "返回测试结果"],
    ["/runs/task/requests?trial=t&offset=50", "返回请求明细"],
    ["/runs/task/trace?trial=t&selected_turn=turn", "返回请求 Trace"],
  ])("names and restores the actual source %s", (target, label) => {
    render(
      <MemoryRouter
        initialEntries={[
          {
            pathname: "/runs/task/diagnostics",
            search: "?trial=t",
            state: { taskReturn: target },
          },
        ]}
      >
        <Workspace />
      </MemoryRouter>,
    );
    const back = screen.getByRole("link", { name: label });
    expect(back).toHaveTextContent(label);
    expect(back).toHaveAttribute("href", target);
    fireEvent.click(back);
    expect(screen.getByLabelText("当前地址").textContent).toBe(target);
  });

  it.each([
    ["/runs", "任务中心"],
    ["/compare", "结果对比"],
    ["/control", "开始测试"],
    ["/settings", "设置"],
    ["/runs/task", "测试详情"],
    ["/runs/task?trial=t&panel=scene", "压测现场"],
    ["/runs/task?panel=results", "测试结果"],
    ["/runs/task/results", "测试结果"],
    ["/runs/task/requests", "请求明细"],
    ["/runs/task/trace", "请求 Trace"],
    ["/runs/task/diagnostics", "监控与诊断"],
  ])("uses the page header as the main heading on %s", (path, title) => {
    render(
      <MemoryRouter initialEntries={[path]}>
        <Workspace />
      </MemoryRouter>,
    );
    expect(
      screen.getByRole("heading", { level: 1, name: title }),
    ).toBeVisible();
    expect(document.title).toBe(`${title} · perf-benchmark`);
    expect(
      screen.getByRole("link", {
        name: path.startsWith("/runs/") ? "返回任务中心" : "返回首页",
      }),
    ).toBeVisible();
    expect(
      screen.queryByRole("navigation", { name: "工作区" }),
    ).not.toBeInTheDocument();
  });
});
