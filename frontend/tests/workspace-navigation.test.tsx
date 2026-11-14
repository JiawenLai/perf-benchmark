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
    const back = screen.getByRole("link", { name: "返回首页" });
    expect(back).toHaveTextContent(/^返回$/);
    expect(back).toHaveAttribute("href", "/dashboard");
    fireEvent.click(back);
    expect(screen.getByLabelText("当前地址")).toHaveTextContent(
      /^\/dashboard$/,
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
      expect(screen.getByRole("link", { name: "返回首页" })).toHaveAttribute(
        "href",
        "/dashboard",
      );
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
    fireEvent.click(screen.getByRole("link", { name: "返回首页" }));
    expect(screen.getByLabelText("当前地址")).toHaveTextContent(
      /^\/dashboard$/,
    );
  });

  it("keeps page identity and return without a global navigation area", () => {
    render(
      <MemoryRouter initialEntries={["/runs"]}>
        <Workspace />
      </MemoryRouter>,
    );
    expect(screen.getByText("任务中心", { exact: true })).toBeVisible();
    expect(screen.getByRole("link", { name: "返回首页" })).toBeVisible();
    expect(
      screen.queryByRole("navigation", { name: "工作区" }),
    ).not.toBeInTheDocument();
  });
});
