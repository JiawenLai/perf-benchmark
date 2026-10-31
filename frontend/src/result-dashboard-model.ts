import type { ChartSeries as FigureSeries } from "./chart-model";
import { numeric, type Row } from "./api";
import { reasonLabel, stateLabel } from "./labels";
import { CHART_COLORS } from "./chart-theme";

export type LoadAxis =
  "concurrency" | "request_rate" | "session_rate" | "trial";
export const LOAD_AXES: Record<LoadAxis, string> = {
  concurrency: "目标并发（请求）",
  request_rate: "目标 Request rate（req/s）",
  session_rate: "目标 Session rate（sessions/s）",
  trial: "独立轮次",
};
export const RESULT_COLORS = CHART_COLORS;
export const objectRow = (value: unknown): Row =>
  value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Row)
    : {};

export function loadValue(trial: Row, axis: LoadAxis): number | null {
  const profile = objectRow(trial.load_profile);
  const comparison = objectRow(trial.comparison);
  if (axis === "concurrency") {
    if (
      comparison.axis_name === "max_concurrency" &&
      comparison.axis_unit === "requests"
    )
      return numeric(comparison.axis_value);
    return numeric(profile.target_concurrency);
  }
  if (axis === "request_rate") return numeric(profile.target_request_rate);
  if (axis === "session_rate") return numeric(profile.target_session_rate);
  return null;
}

export function availableAxes(trials: Row[]): LoadAxis[] {
  return (["concurrency", "request_rate", "session_rate"] as LoadAxis[])
    .filter((axis) => trials.some((trial) => loadValue(trial, axis) !== null))
    .concat("trial");
}

export function loadDescription(trial: Row): string {
  const profile = objectRow(trial.load_profile);
  const concurrency = loadValue(trial, "concurrency");
  const requestRate = loadValue(trial, "request_rate");
  const sessionRate = loadValue(trial, "session_rate");
  const descriptions: string[] = [];
  if (concurrency !== null) descriptions.push(`目标并发 ${concurrency}`);
  if (requestRate !== null) descriptions.push(`目标 ${requestRate} req/s`);
  if (sessionRate !== null) descriptions.push(`目标 ${sessionRate} sessions/s`);
  const cap = numeric(profile.max_concurrency);
  if (cap !== null && cap !== concurrency) descriptions.push(`并发上限 ${cap}`);
  const load = objectRow(profile.load);
  const ramp = numeric(load.ramp_up_s);
  const hold = numeric(load.hold_s);
  if (ramp !== null) descriptions.push(`爬坡 ${ramp}s`);
  if (hold !== null) descriptions.push(`保持 ${hold}s`);
  if (profile.arrival_distribution)
    descriptions.push(String(profile.arrival_distribution));
  return descriptions.join(" · ") || "未记录目标负载";
}

export type MetricIndex = Map<string, Row>;
const metricKey = (trial: string, metric: string, statistic: string) =>
  JSON.stringify([trial, metric, statistic]);
export function indexMetrics(rows: Row[]): MetricIndex {
  return new Map(
    rows
      .filter((row) => row.scope === "trial")
      .map((row) => [
        metricKey(
          String(row.scope_id),
          String(row.metric),
          String(row.statistic),
        ),
        row,
      ]),
  );
}
export const metricRow = (
  index: MetricIndex,
  trial: string,
  metric: string,
  statistic: string,
) => index.get(metricKey(trial, metric, statistic));
export const displayUnit = (row?: Row) =>
  row?.unit === "s"
    ? "ms"
    : row?.unit === "ratio"
      ? "%"
      : String(row?.unit ?? "");
export function displayValue(row?: Row): number | null {
  if (row?.availability !== "available") return null;
  const value = numeric(row.value);
  return value === null
    ? null
    : value * (row.unit === "s" ? 1000 : row.unit === "ratio" ? 100 : 1);
}
export const formatResultNumber = (value: number) =>
  value.toLocaleString(
    "zh-CN",
    Math.abs(value) > 0 && Math.abs(value) < 0.01
      ? { maximumSignificantDigits: 3 }
      : { maximumFractionDigits: 2 },
  );
export const missingReason = (row?: Row) =>
  row ? reasonLabel(row.reason ?? "metric_unavailable") : "未记录此统计值";

export interface ChartSeries {
  metric: string;
  statistic: string;
  label: string;
  color?: string;
}
export interface ChartCell {
  trial: string;
  label: string;
  load: string;
  series: string;
  value: number | null;
  unit: string;
  row?: Row;
}
export interface ResultChart {
  series: FigureSeries[];
  cells: ChartCell[];
  xTitle: string;
  yTitle: string;
  category: boolean;
  excluded: number;
  stacked?: boolean;
}

export interface ChartContext {
  trials: Row[];
  index: MetricIndex;
  labels: Record<string, string>;
  selected?: string;
  axis: LoadAxis;
}
const trialLabel = (context: ChartContext, trial: Row) =>
  context.labels[String(trial.trial_id)] ??
  String(trial.name ?? trial.trial_id);

export function metricChart(
  context: ChartContext,
  definitions: ChartSeries[],
  kind: "load" | "bars" | "stack" | "quantiles" = "load",
): ResultChart {
  const cells: ChartCell[] = [];
  const category =
    kind === "bars" || kind === "stack" || context.axis === "trial";
  const trials = category
    ? context.trials
    : context.trials.filter((t) => loadValue(t, context.axis) !== null);
  const series: FigureSeries[] = definitions.map((entry, i) => ({
    id: entry.metric + ":" + entry.statistic,
    label: entry.label,
    color: entry.color ?? RESULT_COLORS[i % RESULT_COLORS.length],
    kind: category ? "bar" : "scatter",
    points: trials.map((trial) => {
      const id = String(trial.trial_id),
        row = metricRow(context.index, id, entry.metric, entry.statistic);
      const cell: ChartCell = {
        trial: id,
        label: trialLabel(context, trial),
        load: loadDescription(trial),
        series: entry.label,
        value: displayValue(row),
        unit: displayUnit(row),
        row,
      };
      cells.push(cell);
      return {
        id,
        x: category ? cell.label : loadValue(trial, context.axis),
        y: cell.value,
        label: cell.label,
        detail: [
          cell.load,
          "来源 " + String(row?.source ?? "未记录"),
          stateLabel(row?.state),
          cell.value === null ? missingReason(row) : "",
        ],
      };
    }),
  }));
  return {
    series,
    cells,
    xTitle: category ? "独立轮次" : LOAD_AXES[context.axis],
    yTitle: cells.find((c) => c.unit)?.unit ?? "",
    category,
    excluded: context.trials.length - trials.length,
    stacked: kind === "stack",
  };
}
export function latencyThroughputChart(
  context: ChartContext,
  statistic: string,
): ResultChart {
  const cells: ChartCell[] = [];
  const series: FigureSeries[] = [
    {
      id: "tradeoff",
      label: "E2E " + statistic.toUpperCase(),
      kind: "scatter",
      points: context.trials.map((trial) => {
        const id = String(trial.trial_id),
          throughput = metricRow(context.index, id, "workload_rps", "value"),
          latency = metricRow(context.index, id, "e2e", statistic);
        const label = trialLabel(context, trial),
          load = loadDescription(trial);
        for (const [row, name] of [
          [throughput, "实测请求吞吐"],
          [latency, "E2E " + statistic.toUpperCase()],
        ] as const)
          cells.push({
            trial: id,
            label,
            load,
            series: name,
            value: displayValue(row),
            unit: displayUnit(row),
            row,
          });
        return {
          id,
          label,
          x: displayValue(throughput),
          y: displayValue(latency),
          detail: [load],
        };
      }),
    },
  ];
  return {
    series,
    cells,
    xTitle: "实测请求吞吐（req/s）",
    yTitle: "E2E（ms）",
    category: false,
    excluded: 0,
  };
}
