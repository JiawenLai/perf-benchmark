import { afterEach, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import {
  DEFAULT_DISPLAY,
  parseDisplay,
  saveDisplay,
  useDisplayPreferences,
} from "../src/display-preferences";
import ChartPages from "../src/ChartPages";

afterEach(() => {
  cleanup();
  localStorage.clear();
});
it("defaults live monitoring to six per-request metrics and mean/P90 independently of results", () => {
  const { scene, results } = parseDisplay(null);
  expect(scene.metrics).toEqual([
    "ttft",
    "tpot",
    "e2e",
    "itl",
    "input_tokens",
    "output_tokens",
  ]);
  expect(scene.statistics).toEqual(["am", "p90"]);
  expect(scene.charts).toEqual(["metrics"]);
  expect(results.statistics).toEqual(["am", "p90", "p99"]);
});
it("recovers corrupt storage and only accepts bounded, known display choices", () => {
  expect(parseDisplay("invalid")).toEqual(DEFAULT_DISPLAY);
  const parsed = parseDisplay(
    JSON.stringify({
      scene: {
        rows: 999,
        columns: -1,
        charts: ["load", "load", "unknown"],
        metrics: ["ttft", "secret"],
        statistics: [],
      },
      credentials: "never-store",
    }),
  );
  expect(parsed.scene.rows).toBe(DEFAULT_DISPLAY.scene.rows);
  expect(parsed.scene.columns).toBe(DEFAULT_DISPLAY.scene.columns);
  expect(parsed.scene.charts).toEqual(["load"]);
  expect(parsed.scene.metrics).toEqual(["ttft"]);
  expect(parsed.scene.statistics.length).toBeGreaterThan(0);
  expect(parsed).not.toHaveProperty("credentials");
});
it("publishes saved preferences to mounted views and keeps remaining charts reachable", () => {
  function View() {
    const { preferences } = useDisplayPreferences();
    return (
      <>
        <button
          onClick={() =>
            saveDisplay({
              ...DEFAULT_DISPLAY,
              scene: { ...DEFAULT_DISPLAY.scene, rows: 1, columns: 1 },
            })
          }
        >
          save
        </button>
        <ChartPages preference={preferences.scene} label="charts">
          <div>first</div>
          <div>second</div>
        </ChartPages>
      </>
    );
  }
  render(<View />);
  fireEvent.click(screen.getByRole("button", { name: "save" }));
  expect(screen.queryByText("second")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "下一页图表" }));
  expect(screen.getByText("second")).toBeTruthy();
  expect(
    screen.getByRole("button", { name: "下一页图表" }).hasAttribute("disabled"),
  ).toBe(true);
});
