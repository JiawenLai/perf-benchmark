import { numeric, type Row } from "./api";
import { metricLabel, statisticLabel } from "./labels";
import {
  displayUnit,
  displayValue,
  loadValue,
  missingReason,
  type LoadAxis,
} from "./result-dashboard-model";

export interface MetricOption {
  key: string;
  metric: string;
  statistic: string;
  label: string;
}
export const metricKey = (row: Row) => `${row.metric}:${row.statistic}`;
export const metricOptionLabel = (metric: string, statistic: string) =>
  `${metricLabel(metric)}${!statistic || statistic === "value" ? "" : ` / ${statisticLabel(statistic)}`}`;
export function trialLoadAxis(trial: Row): Exclude<LoadAxis, "trial"> | null {
  if (loadValue(trial, "request_rate") !== null) return "request_rate";
  if (loadValue(trial, "session_rate") !== null) return "session_rate";
  if (loadValue(trial, "concurrency") !== null) return "concurrency";
  return null;
}
export function metricOptions(rows: Row[]): MetricOption[] {
  return [
    ...new Map(
      rows
        .filter(
          (row) =>
            typeof row.metric === "string" && typeof row.statistic === "string",
        )
        .map((row) => {
          const key = metricKey(row);
          const metric = String(row.metric),
            statistic = String(row.statistic);
          return [
            key,
            {
              key,
              metric,
              statistic,
              label: metricOptionLabel(metric, statistic),
            },
          ];
        }),
    ).values(),
  ].sort((a, b) => a.key.localeCompare(b.key));
}

// Counts belong to the statistic, even when a plugin records the metric's unit.
export function metricDisplay(row?: Row) {
  if (row && ["n", "eligible_n"].includes(String(row.statistic))) {
    return {
      value: row.availability === "available" ? numeric(row.value) : null,
      unit: "样本",
    };
  }
  return { value: displayValue(row), unit: displayUnit(row) };
}
export function axisValue(rows: Row[], trial: Row, key: string) {
  if (key.startsWith("load:")) {
    const axis = key.slice(5) as LoadAxis;
    const value = loadValue(trial, axis);
    return {
      value,
      unit:
        axis === "concurrency"
          ? "requests"
          : axis === "session_rate"
            ? "sessions/s"
            : "req/s",
      reason: value === null ? "未记录目标负载" : "",
    };
  }
  const row = rows.find(
    (r) =>
      r.scope === "trial" &&
      r.scope_id === trial.trial_id &&
      metricKey(r) === key,
  );
  return { ...metricDisplay(row), reason: missingReason(row) };
}
