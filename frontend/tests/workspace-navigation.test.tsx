import { afterEach, describe, expect, it } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import WorkbenchShell from "../src/platform/WorkbenchShell";

afterEach(cleanup);

function Workspace() {
  const location = useLocation();
  return (
    <WorkbenchShell focused={location.pathname.startsWith("/runs/")}>
      <output aria-label="当前地址">
        {location.pathname + location.search}
      </output>
    </WorkbenchShell>
  );
}

describe("workspace navigation", () => {
  it("returns a task to the original filtered and paginated list", () => {
    const list = "/runs?search=model&status=failed&page=3";
    render(
      <MemoryRouter
        initialEntries={[
          `/runs/task?${new URLSearchParams({ return_to: list })}`,
        ]}
      >
        <Workspace />
      </MemoryRouter>,
    );
    const back = screen.getByRole("link", { name: "返回上一级" });
    expect(back).toHaveTextContent("返回任务中心");
    fireEvent.click(back);
    expect(screen.getByLabelText("当前地址")).toHaveTextContent(list);
  });

  it.each([
    "https://outside.example/runs",
    "//outside.example/runs",
    "/settings",
  ])(
    "ignores a return destination outside the task list: %s",
    (destination) => {
      render(
        <MemoryRouter
          initialEntries={[
            `/runs/task?${new URLSearchParams({ return_to: destination })}`,
          ]}
        >
          <Workspace />
        </MemoryRouter>,
      );
      expect(screen.getByRole("link", { name: "返回上一级" })).toHaveAttribute(
        "href",
        "/runs",
      );
    },
  );

  it("keeps the list destination while returning from a scoped request page", () => {
    const list = "/runs?status=running&page=2";
    render(
      <MemoryRouter
        initialEntries={[
          `/runs/task/requests?${new URLSearchParams({ return_to: list, trial: "t", offset: "50" })}`,
        ]}
      >
        <Workspace />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole("link", { name: "返回上一级" }));
    expect(screen.getByLabelText("当前地址").textContent).toContain("trial=t");
    fireEvent.click(screen.getByRole("link", { name: "返回上一级" }));
    expect(screen.getByLabelText("当前地址")).toHaveTextContent(list);
  });

  it("offers direct routes between working pages without visiting the homepage", () => {
    render(
      <MemoryRouter initialEntries={["/runs"]}>
        <Workspace />
      </MemoryRouter>,
    );
    const links = screen.getByRole("navigation", { name: "工作区" });
    expect(links).toBeVisible();
    fireEvent.click(screen.getByRole("link", { name: /^开始测试$/ }));
    expect(screen.getByLabelText("当前地址")).toHaveTextContent("/control");
  });
});
