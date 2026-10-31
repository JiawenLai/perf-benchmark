import type { ChartSeries } from "./chart-model";
import type { Row } from "./api";
import {
  displayUnit,
  displayValue,
  indexMetrics,
  loadDescription,
  loadValue,
  metricRow,
  missingReason,
  RESULT_COLORS,
  type LoadAxis,
} from "./result-dashboard-model";

export interface ComparedRun {
  id: string;
  label: string;
  trials: Row[];
  metrics: Row[];
}

export function selectedRuns(params: URLSearchParams): string[] {
  const pair = [params.get("baseline"), params.get("candidate")]
    .filter((id): id is string => !!id?.trim())
    .map((id) => id.trim());
  const all = [
    ...new Set([
      ...(params.get("runs") || "")
        .split(",")
        .map((id) => id.trim())
        .filter(Boolean),
      ...pair,
    ]),
  ];
  const allowed = new Set([...new Set([...pair, ...all])].slice(0, 4));
  return all.filter((id) => allowed.has(id));
}

export function comparisonPair(params: URLSearchParams) {
  const ids = selectedRuns(params);
  const baseline = params.get("baseline") || ids[0] || "";
  const candidate =
    params.get("candidate") || ids.find((id) => id !== baseline) || "";
  return { baseline, candidate };
}

export function replaceRuns(params: URLSearchParams, ids: string[]) {
  const next = new URLSearchParams(params);
  const previous = comparisonPair(params);
  const unique = [...new Set(ids)].slice(0, 4);
  if (unique.length) next.set("runs", unique.join(","));
  else next.delete("runs");
  const baseline = unique.includes(previous.baseline)
    ? previous.baseline
    : unique[0];
  const candidate =
    unique.includes(previous.candidate) && previous.candidate !== baseline
      ? previous.candidate
      : unique.find((id) => id !== baseline);
  for (const [key, value] of [
    ["baseline", baseline],
    ["candidate", candidate],
  ] as const) {
    if (value) next.set(key, value);
    else next.delete(key);
    if (value !== previous[key]) next.delete(key + "_trial");
  }
  return next;
}

export interface ComparedCell {
  runId: string;
  runLabel: string;
  trialId: string;
  trialLabel: string;
  load: string;
  x: number | null;
  value: number | null;
  unit: string;
  reason: string;
  row?: Row;
}

export function multiRunChart(
  runs: ComparedRun[],
  axis: Exclude<LoadAxis, "trial">,
  metric: string,
  statistic: string,
) {
  const cells: ComparedCell[] = runs.flatMap((run) => {
    const index = indexMetrics(run.metrics);
    return run.trials.map((trial) => {
      const trialId = String(trial.trial_id);
      const row = metricRow(index, trialId, metric, statistic);
      const value = displayValue(row);
      const x = loadValue(trial, axis);
      return {
        runId: run.id,
        runLabel: run.label,
        trialId,
        trialLabel: String(trial.name ?? trialId),
        load: loadDescription(trial),
        x,
        value,
        unit: displayUnit(row),
        reason:
          x === null
            ? "未记录此目标负载"
            : value === null
              ? missingReason(row)
              : "",
        row,
      };
    });
  });
  const units = [
    ...new Set(
      cells
        .filter((cell) => cell.value !== null && cell.x !== null)
        .map((cell) => cell.unit),
    ),
  ];

  const figures = units.map((unit) => ({
    unit,
    series: runs
      .map((run, index): ChartSeries => ({
        id: run.id,
        label: run.label + " · " + run.id.slice(-8),
        kind: "scatter",
        color: RESULT_COLORS[index],
        points: cells
          .filter((c) => c.runId === run.id && c.unit === unit && c.x !== null)
          .sort((a, b) => a.x! - b.x!)
          .map((c) => ({
            id: c.trialId,
            x: c.x,
            y: c.value,
            label: c.runLabel + " / " + c.trialLabel,
            detail: [
              c.load,
              "来源 " + String(c.row?.source ?? "未记录来源"),
              String(c.row?.state ?? "未记录状态"),
            ],
          })),
      }))
      .filter((s) => s.points.length),
  }));
  return { cells, figures, missing: cells.filter((cell) => cell.reason) };
}
