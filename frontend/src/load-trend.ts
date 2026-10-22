import { numeric, type Row } from "./api";
import { objectRow } from "./result-dashboard-model";

const AXES = [
  [
    "target_concurrency",
    "requests",
    "actual_in_flight_concurrency",
    "目标并发",
  ],
  ["target_request_rate", "req/s", "offered_rps", "目标请求率"],
  [
    "target_session_rate",
    "sessions/s",
    "actual_session_rate",
    "目标 Session 率",
  ],
] as const;

/** Bounded samples of the nominal configuration, independent of achieved load or stop. */
export function plannedLoadRows(trial: Row, from?: number, to?: number): Row[] {
  const schedule = objectRow(trial.load_schedule);
  const scheduledProfile = objectRow(schedule.profile);
  const profile = Object.keys(scheduledProfile).length
    ? scheduledProfile
    : objectRow(trial.load_profile);
  const load = objectRow(profile.load);
  const segmented =
    profile.load != null ||
    schedule.ramp_up_s !== undefined ||
    schedule.hold_s !== undefined;
  const ramp = numeric(schedule.ramp_up_s) ?? numeric(load.ramp_up_s);
  const hold = numeric(schedule.hold_s) ?? numeric(load.hold_s);
  const start = segmented ? numeric(schedule.start_ms) : (from ?? null);
  if (
    start === null ||
    !Number.isFinite(start) ||
    (from !== undefined && !Number.isFinite(from)) ||
    (to !== undefined && !Number.isFinite(to)) ||
    (segmented && (ramp === null || ramp < 0 || hold === null || hold <= 0))
  )
    return [];
  const end = segmented ? start + (ramp! + hold!) * 1000 : to;
  if (end === undefined || !Number.isFinite(end)) return [];
  const left = Math.max(start, from ?? start);
  const right = Math.min(end, to ?? end);
  if (right <= left) return [];

  return AXES.flatMap(([field, unit, metric, series]) => {
    const target = numeric(profile[field]);
    const concurrency = unit === "requests";
    if (
      target === null ||
      target <= 0 ||
      (concurrency && !Number.isInteger(target))
    )
      return [];
    const rampMs = segmented ? ramp! * 1000 : 0;
    const valueAt = (time: number) => {
      const fraction = rampMs ? Math.min(1, (time - start) / rampMs) : 1;
      return concurrency
        ? 1 + Math.floor((target - 1) * fraction)
        : target * fraction;
    };
    const row = (time: number, value = valueAt(time)): Row => ({
      time,
      value,
      series,
      metric,
      series_kind: "planned",
      availability: "available",
      unit,
      basis: "目标计划采样示意，不代表实际施压量或达标事实",
    });
    const steps = rampMs ? Math.min(200, concurrency ? target - 1 : 100) : 0;
    const anchors = Array.from({ length: steps + 1 }, (_, i) => {
      const fraction = steps ? i / steps : 0;
      const time = start + rampMs * fraction;
      const value = concurrency && steps === target - 1 ? 1 + i : valueAt(time);
      return row(time, value);
    }).filter(
      (sample) => Number(sample.time) > left && Number(sample.time) < right,
    );
    const samples = [row(left), ...anchors, row(right)];
    return samples.flatMap((sample, i) =>
      concurrency && i > 0 && samples[i - 1].value !== sample.value
        ? [{ ...sample, value: samples[i - 1].value }, sample]
        : [sample],
    );
  });
}
