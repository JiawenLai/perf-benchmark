import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import TrialBar from "../src/TrialBar";

afterEach(cleanup);
it("preserves the selected Trial through lifecycle changes and returns only on click", () => {
  const onSelect = vi.fn();
  const trials = [
    { trial_id: "a", name: "并发 4", ordinal: 0, status: "succeeded" },
    { trial_id: "b", name: "并发 8", ordinal: 1, status: "running" },
    { trial_id: "c", name: "并发 16", ordinal: 2, status: "pending" },
  ];
  const view = render(
    <TrialBar trials={trials} selected="a" onSelect={onSelect} />,
  );
  expect(screen.getByText("待运行")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "返回运行中轮次" }));
  expect(onSelect).toHaveBeenLastCalledWith("b");
  onSelect.mockClear();
  view.rerender(
    <TrialBar
      trials={trials.map((t) => ({
        ...t,
        status: t.trial_id === "c" ? "running" : "succeeded",
      }))}
      selected="a"
      onSelect={onSelect}
    />,
  );
  expect(onSelect).not.toHaveBeenCalled();
  expect(
    screen.getByRole("button", { name: /并发 4/ }).getAttribute("aria-pressed"),
  ).toBe("true");
  fireEvent.click(screen.getByRole("button", { name: "返回运行中轮次" }));
  expect(onSelect).toHaveBeenLastCalledWith("c");
});
