import { afterAll, afterEach, beforeAll, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import StagePipeline from "../src/platform/StagePipeline";
import content from "../src/platform/homepage.config.json";

afterEach(cleanup);
beforeAll(() => {
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({
      matches: false,
      addEventListener() {},
      removeEventListener() {},
    })),
  );
});
afterAll(() => vi.unstubAllGlobals());
const setup = () => render(<StagePipeline stages={content.workflow.stages} />);

it("makes each of the eight actual Stages a first-class tab and shows one linked panel", () => {
  setup();
  const tabs = screen.getAllByRole("tab");
  expect(tabs).toHaveLength(8);
  for (const [index, stage] of content.workflow.stages.entries()) {
    expect(tabs[index].textContent).toContain(stage.id);
    fireEvent.click(tabs[index]);
    expect(tabs[index].getAttribute("aria-selected")).toBe("true");
    const panel = screen.getByRole("tabpanel");
    expect(panel.id).toBe(tabs[index].getAttribute("aria-controls"));
    expect(panel.getAttribute("aria-labelledby")).toBe(tabs[index].id);
    expect(panel.textContent).toContain(stage.description);
    expect(screen.getAllByRole("tabpanel")).toHaveLength(1);
  }
});

it("removes replay actions and the old four-phase presentation", () => {
  setup();
  expect(screen.queryByRole("button", { name: /重播/ })).toBeNull();
  expect(screen.queryByRole("tab", { name: /^1 负载准备$/ })).toBeNull();
  expect(screen.queryByRole("tab", { name: /^2 测试执行$/ })).toBeNull();
});

it("shows the distinct Stage illustration without a table or extra controls", () => {
  setup();
  const tabs = screen.getAllByRole("tab");
  const illustrations = new Set<string>();
  for (const [index, stage] of content.workflow.stages.entries()) {
    fireEvent.click(tabs[index]);
    const panel = screen.getByRole("tabpanel");
    expect(panel.querySelector(`[data-demo="${stage.id}"]`)).not.toBeNull();
    const illustration = within(panel).getByRole("img");
    expect(illustration.getAttribute("aria-label")).toBeTruthy();
    illustrations.add(illustration.innerHTML);
    expect(panel.querySelector("table")).toBeNull();
    expect(within(panel).queryByRole("button")).toBeNull();
  }
  expect(illustrations.size).toBe(8);
});

it("moves focus and selection across eight Stages with arrows, Home, End and number keys", () => {
  setup();
  const tabs = screen.getAllByRole("tab");
  tabs[0].focus();
  for (const [key, index] of [
    ["ArrowLeft", 7],
    ["ArrowRight", 0],
    ["End", 7],
    ["Home", 0],
    ["6", 5],
    ["8", 7],
  ] as const) {
    fireEvent.keyDown(document.activeElement!, { key });
    expect(document.activeElement).toBe(tabs[index]);
    expect(tabs[index].getAttribute("aria-selected")).toBe("true");
    expect(tabs.filter((tab) => tab.tabIndex === 0)).toEqual([tabs[index]]);
  }
});
