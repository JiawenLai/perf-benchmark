import { describe, expect, it } from "vitest";
import type { Row } from "../src/api";
import { loadMoment } from "../src/load-story";

const START = 1000000;
const trial = (overrides: Row = {}): Row => ({
  status: "running",
  load_schedule: {
    profile: { target_concurrency: 8 },
    ramp_up_s: 10,
    hold_s: 20,
    start_ms: START,
    stage: "ramp",
    elapsed_s: 5,
    position_ms: START + 5000,
    planned_concurrency: 4,
    ...overrides,
  },
});

describe("committed plan facts", () => {
  it("uses the backend target without reconstructing it from browser time or elapsed duration", () => {
    const row = trial({
      planned_concurrency: 3,
      elapsed_s: 9,
      position_ms: START + 4999,
    });
    expect(loadMoment(row)).toMatchObject({
      currentTarget: 3,
      duration: 30,
      phase: "ramp",
      availability: "available",
    });
    expect(loadMoment(row).note).toContain("不是 GPU Prefill");
  });

  it.each([
    ["hold", "目标保持"],
    ["drain", "排空"],
  ])("uses the backend %s stage", (stage, label) => {
    expect(loadMoment(trial({ stage, planned_concurrency: 8 }))).toMatchObject({
      phase: stage,
      label,
      currentTarget: 8,
    });
  });

  it.each([
    ["cancelled", "已取消"],
    ["failed", "已失败"],
    ["succeeded", "已结束"],
  ])("keeps the recorded early stop for a %s Trial", (status, label) => {
    const row = trial({
      stage: "finished",
      elapsed_s: 2,
      position_ms: START + 2000,
      planned_concurrency: 2,
    });
    row.status = status;
    expect(loadMoment(row)).toMatchObject({
      phase: "finished",
      label,
      currentTarget: 2,
      duration: 30,
    });
  });

  it.each(["cancelled", "failed", "succeeded"])(
    "keeps the terminal plan unknown without a reliable stop (%s)",
    (status) => {
      const row = trial({
        stage: "finished",
        elapsed_s: null,
        position_ms: null,
        planned_concurrency: null,
      });
      row.status = status;
      expect(loadMoment(row)).toMatchObject({
        phase: "unknown",
        availability: "unavailable",
        currentTarget: null,
      });
      expect(loadMoment(row).reason).toContain("可靠停止位置");
    },
  );

  it("preserves an observed monotonic stop without inventing a wall-clock origin", () => {
    const row = trial({
      stage: "finished",
      elapsed_s: 2,
      position_ms: null,
      planned_concurrency: 2,
    });
    row.status = "failed";
    expect(loadMoment(row)).toMatchObject({
      phase: "finished",
      label: "已失败",
      currentTarget: 2,
      availability: "available",
    });
  });

  it("does not substitute Trial lifecycle timestamps for the reliable load clock", () => {
    const row = trial({
      stage: "not_started",
      start_ms: null,
      elapsed_s: null,
    });
    row.started_at = "2026-01-01T00:00:00Z";
    expect(loadMoment(row)).toMatchObject({
      phase: "not_started",
      currentTarget: null,
      availability: "unavailable",
    });
  });

  it("preserves a missing-clock observation as unknown", () => {
    const row = trial({
      stage: "clock_not_observed",
      elapsed_s: null,
      position_ms: null,
      planned_concurrency: null,
    });
    expect(loadMoment(row)).toMatchObject({
      phase: "unknown",
      availability: "unavailable",
      currentTarget: null,
    });
    expect(loadMoment(row).reason).toContain("时钟锚点");
  });

  it.each([
    [
      { target_request_rate: 100, max_concurrency: 64 },
      { planned_request_rate: 50 },
      "req/s",
      50,
      100,
    ],
    [
      { target_session_rate: 20 },
      { planned_session_rate: 10 },
      "sessions/s",
      10,
      20,
    ],
  ])(
    "uses the recorded rate axis and keeps the safety cap distinct",
    (profile, planned, unit, currentTarget, target) => {
      expect(loadMoment(trial({ profile, ...planned }))).toMatchObject({
        unit,
        currentTarget,
        target,
        availability: "available",
      });
    },
  );

  it("preserves a request-rate target at an early failed stop", () => {
    const row = trial({
      profile: { target_request_rate: 100 },
      stage: "finished",
      elapsed_s: 2,
      planned_request_rate: 20,
    });
    row.status = "failed";
    expect(loadMoment(row)).toMatchObject({
      phase: "finished",
      label: "已失败",
      currentTarget: 20,
      unit: "req/s",
    });
  });

  it("keeps the recorded C1 and zero-ramp targets", () => {
    expect(
      loadMoment(
        trial({
          profile: { target_concurrency: 1 },
          stage: "hold",
          planned_concurrency: 1,
        }),
      ),
    ).toMatchObject({ currentTarget: 1, target: 1 });
    expect(
      loadMoment(
        trial({ ramp_up_s: 0, stage: "hold", planned_concurrency: 8 }),
      ),
    ).toMatchObject({ kind: "constant", phase: "hold", currentTarget: 8 });
  });
});

describe("profiles without a segmented hold plan", () => {
  it("uses a typed fixed target without inventing a duration", () => {
    expect(
      loadMoment({ load_profile: { target_concurrency: 16, load: null } }),
    ).toMatchObject({
      kind: "constant",
      phase: "constant",
      target: 16,
      currentTarget: 16,
      unit: "requests",
      duration: null,
    });
  });
  it.each([
    [{ target_request_rate: 30 }, "req/s"],
    [{ target_session_rate: 30 }, "sessions/s"],
  ])("uses the typed fixed rate and unit", (load_profile, unit) => {
    expect(loadMoment({ load_profile })).toMatchObject({
      kind: "constant",
      currentTarget: 30,
      unit,
    });
  });
  it("does not invent a target when the Trial API has no fixed profile", () => {
    expect(
      loadMoment({
        status: "running",
        load_profile: null,
        load_schedule: null,
      }),
    ).toMatchObject({
      kind: "unplanned",
      label: "未设置分段计划",
      target: null,
      duration: null,
      availability: "unavailable",
    });
    expect(loadMoment(undefined).availability).toBe("unavailable");
  });
  it("keeps the nominal duration but leaves the current target unknown without startup facts", () => {
    expect(
      loadMoment({
        load_profile: {
          target_concurrency: 8,
          load: { ramp_up_s: 10, hold_s: 20 },
        },
      }),
    ).toMatchObject({
      kind: "ramp",
      duration: 30,
      currentTarget: null,
      availability: "unavailable",
    });
  });
});
