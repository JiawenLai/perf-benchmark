import { describe, expect, it } from "vitest";
import type { Row } from "../src/api";
import { plannedLoadRows } from "../src/load-trend";

const START = 1_000_000;
const trial = (schedule: Row = {}): Row => ({
  status: "running",
  load_schedule: {
    profile: { target_concurrency: 8 },
    start_ms: START,
    ramp_up_s: 7,
    hold_s: 20,
    ...schedule,
  },
});

describe("nominal segmented load curves", () => {
  it("preserves discrete concurrency steps and the full hold endpoint", () => {
    const rows = plannedLoadRows(trial());
    expect(rows[0]).toMatchObject({ time: START, value: 1, unit: "requests" });
    expect(rows.filter((row) => row.time === START + 1000)).toMatchObject([
      { value: 1 },
      { value: 2 },
    ]);
    expect(rows.at(-1)).toMatchObject({ time: START + 27000, value: 8 });
    expect(rows.every((row) => row.series_kind === "planned")).toBe(true);
    expect(rows.every((row) => String(row.basis).includes("采样示意"))).toBe(
      true,
    );
    expect(rows.every((row) => String(row.basis).includes("不代表实际"))).toBe(
      true,
    );
  });

  it("bounds sampling for enormous concurrency and keeps every value finite", () => {
    const rows = plannedLoadRows(
      trial({ profile: { target_concurrency: 1_000_000_000_000 } }),
    );
    expect(rows.length).toBeLessThanOrEqual(403);
    expect(rows.at(-1)?.value).toBe(1_000_000_000_000);
    expect(rows.every((row) => Number.isFinite(row.value))).toBe(true);
    expect(rows.every((row) => Number.isInteger(row.value))).toBe(true);
    expect(
      rows.every(
        (row, i) => i === 0 || Number(row.value) >= Number(rows[i - 1].value),
      ),
    ).toBe(true);
  });

  it.each([
    [{ profile: { target_concurrency: 1 } }, 1],
    [{ ramp_up_s: 0 }, 8],
  ])("draws a horizontal concurrency target for %j", (schedule, target) => {
    const rows = plannedLoadRows(trial(schedule));
    expect(rows).toHaveLength(2);
    expect(rows.every((row) => row.value === target)).toBe(true);
  });

  it.each([
    ["target_request_rate", "req/s", "offered_rps"],
    ["target_session_rate", "sessions/s", "actual_session_rate"],
  ])("draws a linear rate using its own unit (%s)", (field, unit, metric) => {
    const rows = plannedLoadRows(
      trial({ profile: { [field]: 100, max_concurrency: 64 }, ramp_up_s: 10 }),
    );
    expect(rows).toHaveLength(102);
    expect(rows[0]).toMatchObject({ value: 0, unit, metric });
    expect(rows.find((row) => row.time === START + 5000)?.value).toBe(50);
    expect(rows.at(-1)?.value).toBe(100);
    expect(rows.every((row) => row.unit === unit)).toBe(true);
  });

  it("keeps simultaneous request and Session rate axes distinct", () => {
    const rows = plannedLoadRows(
      trial({ profile: { target_request_rate: 100, target_session_rate: 10 } }),
    );
    expect(new Set(rows.map((row) => row.unit))).toEqual(
      new Set(["req/s", "sessions/s"]),
    );
    expect(new Set(rows.map((row) => row.series)).size).toBe(2);
  });

  it("uses typed load_profile when the schedule only supplies the reliable origin", () => {
    expect(
      plannedLoadRows({
        load_schedule: { start_ms: START },
        load_profile: {
          target_concurrency: 4,
          load: { ramp_up_s: 3, hold_s: 5 },
        },
      }).at(-1),
    ).toMatchObject({ time: START + 8000, value: 4 });
  });

  it("retains the entire nominal configuration after early cancellation", () => {
    const running = trial();
    const cancelled = {
      ...running,
      status: "cancelled",
      load_schedule: {
        ...(running.load_schedule as Row),
        stage: "finished",
        elapsed_s: 2,
        position_ms: START + 2000,
      },
    };
    expect(plannedLoadRows(cancelled)).toEqual(plannedLoadRows(running));
    expect(plannedLoadRows(cancelled).at(-1)?.time).toBe(START + 27000);
  });
});

describe("curve bounds and unknown clocks", () => {
  it("clips both boundaries and evaluates the target at the clipped edges", () => {
    const rows = plannedLoadRows(
      trial({ ramp_up_s: 10 }),
      START + 7500,
      START + 15000,
    );
    expect(rows[0]).toMatchObject({ time: START + 7500, value: 6 });
    expect(rows.at(-1)).toMatchObject({ time: START + 15000, value: 8 });
    expect(
      rows.every(
        (row) =>
          Number(row.time) >= START + 7500 && Number(row.time) <= START + 15000,
      ),
    ).toBe(true);
  });

  it("intersects supplied bounds with the nominal plan, including single-sided bounds", () => {
    expect(plannedLoadRows(trial(), START - 1000, START + 100000)).toEqual(
      plannedLoadRows(trial()),
    );
    expect(plannedLoadRows(trial(), undefined, START + 5000).at(-1)?.time).toBe(
      START + 5000,
    );
    expect(plannedLoadRows(trial(), START + 20000)[0]?.time).toBe(
      START + 20000,
    );
    expect(plannedLoadRows(trial(), START + 30000)).toEqual([]);
    expect(plannedLoadRows(trial(), undefined, START - 1)).toEqual([]);
  });

  it("does not substitute supplied bounds or lifecycle time for a missing plan origin", () => {
    const row = trial({ start_ms: null });
    row.started_at = "2026-01-01T00:00:00Z";
    expect(plannedLoadRows(row, START, START + 10000)).toEqual([]);
  });

  it.each([
    [undefined, undefined],
    [START, undefined],
    [undefined, START + 10000],
    [START, START],
    [START + 1, START],
    [Number.NaN, START + 10000],
    [START, Number.POSITIVE_INFINITY],
  ])(
    "requires a finite nonempty interval for fixed load (%s, %s)",
    (from, to) => {
      expect(
        plannedLoadRows({ load_profile: { target_concurrency: 16 } }, from, to),
      ).toEqual([]);
    },
  );

  it("draws fixed load over exactly the provided bounds without inventing an origin", () => {
    expect(
      plannedLoadRows({ load_profile: { target_concurrency: 16 } }, 0, 10000),
    ).toMatchObject([
      { time: 0, value: 16, unit: "requests" },
      { time: 10000, value: 16, unit: "requests" },
    ]);
  });

  it.each([
    { ramp_up_s: -1 },
    { hold_s: 0 },
    { hold_s: null },
    { profile: { target_concurrency: 0 } },
    { profile: { target_concurrency: 1.5 } },
    { profile: { target_request_rate: Number.POSITIVE_INFINITY } },
    { profile: {} },
  ])(
    "preserves unknown or invalid plans as an empty curve (%j)",
    (schedule) => {
      expect(plannedLoadRows(trial(schedule))).toEqual([]);
    },
  );
});
