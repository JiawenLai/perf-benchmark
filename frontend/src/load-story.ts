import { numeric, terminal, type Row } from "./api";
import { objectRow } from "./result-dashboard-model";

export interface LoadMoment {
  kind: "ramp" | "constant" | "unplanned";
  phase:
    | "ramp"
    | "hold"
    | "drain"
    | "finished"
    | "not_started"
    | "constant"
    | "unknown";
  label: string;
  currentTarget: number | null;
  target: number | null;
  unit: "requests" | "req/s" | "sessions/s" | null;
  duration: number | null;
  availability: "available" | "unavailable";
  reason: string | null;
  note: string;
}

const NOTE =
  "这是计划目标，不代表实测并发。首输出前包含排队与网络等待，不是 GPU Prefill。";
const PHASE_LABELS: Record<LoadMoment["phase"], string> = {
  ramp: "逐步升压",
  hold: "目标保持",
  drain: "排空",
  finished: "已结束",
  not_started: "等待调度起点",
  constant: "固定负载",
  unknown: "计划位置未知",
};
const AXES = [
  ["target_concurrency", "planned_concurrency", "requests"],
  ["target_request_rate", "planned_request_rate", "req/s"],
  ["target_session_rate", "planned_session_rate", "sessions/s"],
] as const;

/** A display projection of the plan; it never derives measured load or metrics. */
export function loadMoment(trial: Row | undefined): LoadMoment {
  const schedule = objectRow(trial?.load_schedule);
  const scheduleProfile = objectRow(schedule.profile);
  const savedProfile = objectRow(trial?.load_profile);
  const profile = Object.keys(scheduleProfile).length
    ? scheduleProfile
    : savedProfile;
  const axis = AXES.find(([field]) => (numeric(profile[field]) ?? 0) > 0);
  const target = axis ? numeric(profile[axis[0]]) : null;
  const base: LoadMoment = {
    kind: "unplanned",
    phase: "unknown",
    label: "未设置分段计划",
    target,
    currentTarget: null,
    unit: axis?.[2] ?? null,
    duration: null,
    availability: "unavailable",
    reason: "未设置分段计划",
    note: NOTE,
  };
  const load = objectRow(profile.load);
  const ramp = numeric(schedule.ramp_up_s) ?? numeric(load.ramp_up_s);
  const hold = numeric(schedule.hold_s) ?? numeric(load.hold_s);
  if (ramp === null || ramp < 0 || hold === null || hold <= 0) {
    return axis
      ? {
          ...base,
          kind: "constant",
          phase: "constant",
          label: "固定负载",
          currentTarget: target,
          availability: "available",
          reason: "未设置分段计划与时长；显示已记录的固定目标",
        }
      : base;
  }
  const result: LoadMoment = {
    ...base,
    kind: ramp > 0 ? "ramp" : "constant",
    label: PHASE_LABELS.unknown,
    duration: (Math.trunc(ramp * 1e9) + Math.trunc(hold * 1e9)) / 1e9,
  };
  const elapsed = numeric(schedule.elapsed_s);
  if (elapsed === null || elapsed < 0) {
    const phase = schedule.stage === "not_started" ? "not_started" : "unknown";
    return {
      ...result,
      phase,
      label: PHASE_LABELS[phase],
      reason: terminal(trial?.status)
        ? "已结束但未记录可靠停止位置"
        : schedule.stage === "clock_not_observed"
          ? "缺少时钟锚点，无法对齐当前计划"
          : "可靠调度起点与当前位置尚未提交",
    };
  }
  const stage = schedule.stage;
  const phase =
    stage === "ramp" ||
    stage === "hold" ||
    stage === "drain" ||
    stage === "finished" ||
    stage === "not_started"
      ? stage
      : "unknown";
  result.currentTarget = axis ? numeric(schedule[axis[1]]) : null;
  result.phase = phase;
  result.label =
    phase === "finished" && trial?.status === "cancelled"
      ? "已取消"
      : phase === "finished" && trial?.status === "failed"
        ? "已失败"
        : PHASE_LABELS[phase];
  result.availability =
    axis && (result.currentTarget !== null || phase === "not_started")
      ? "available"
      : "unavailable";
  result.reason =
    result.availability === "available" ? null : "未记录可用的计划目标";
  return result;
}
