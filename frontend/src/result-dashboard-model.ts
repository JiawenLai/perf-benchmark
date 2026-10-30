import type { Data } from "plotly.js";
import { numeric, type Row } from "./api";
import { reasonLabel, stateLabel } from "./labels";
import { CHART_COLORS, CHART_INK } from "./chart-theme";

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
  traces: Data[];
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
const pointMeta = (cell: ChartCell) => [
  cell.trial,
  cell.label,
  cell.load,
  cell.series,
  cell.unit,
  String(cell.row?.source ?? "未记录来源"),
  cell.row?.availability === "available"
    ? String(cell.row.value ?? "N/A")
    : "N/A",
  String(cell.row?.unit ?? ""),
  stateLabel(cell.row?.state),
];
const HOVER =
  "%{customdata[1]} · %{customdata[2]}<br>%{customdata[3]}: %{y:.5g} %{customdata[4]}<br>来源 %{customdata[5]} · %{customdata[8]}<br>原始值 %{customdata[6]} %{customdata[7]}<extra></extra>";

export function metricChart(
  context: ChartContext,
  series: ChartSeries[],
  kind: "load" | "bars" | "stack" | "quantiles" = "load",
): ResultChart {
  const cells: ChartCell[] = [];
  const categorical =
    kind === "bars" || kind === "stack" || context.axis === "trial";
  const singleQuantiles = kind === "quantiles" && context.trials.length === 1;
  const usableTrials =
    categorical || singleQuantiles
      ? context.trials
      : context.trials.filter(
          (trial) => loadValue(trial, context.axis) !== null,
        );
  const traces: Data[] = [];
  for (const [seriesIndex, entry] of series.entries()) {
    const points = usableTrials.map((trial) => {
      const id = String(trial.trial_id);
      const row = metricRow(context.index, id, entry.metric, entry.statistic);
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
      return { trial, cell };
    });
    const colors = points.map(({ trial }) =>
      series.length === 1
        ? RESULT_COLORS[context.trials.indexOf(trial) % RESULT_COLORS.length]
        : (entry.color ?? RESULT_COLORS[seriesIndex % RESULT_COLORS.length]),
    );
    const trace: Data = {
      type: categorical && !singleQuantiles ? "bar" : "scatter",
      name: entry.label,
      x: points.map(({ trial, cell }) =>
        singleQuantiles
          ? entry.label
          : categorical
            ? cell.label
            : loadValue(trial, context.axis),
      ),
      y: points.map(({ cell }) => cell.value),
      customdata: points.map(({ cell }) => pointMeta(cell)),
      hovertemplate: HOVER,
      marker: {
        color: colors,
        opacity: points.map(({ cell }) =>
          !context.selected || context.selected === cell.trial ? 1 : 0.48,
        ),
        line: {
          color: CHART_INK,
          width: points.map(({ cell }) =>
            context.selected === cell.trial ? 2 : 0,
          ),
        },
        ...(!categorical || singleQuantiles
          ? {
              size: points.map(({ cell }) =>
                context.selected === cell.trial ? 13 : 10,
              ),
              symbol: (["circle", "diamond", "square", "triangle-up"] as const)[
                seriesIndex % 4
              ],
            }
          : {}),
      },
      showlegend: series.length > 1,
      ...(!categorical || singleQuantiles
        ? { mode: "markers", connectgaps: false }
        : {}),
    };
    traces.push(trace);
  }
  return {
    traces,
    cells,
    xTitle: singleQuantiles
      ? "正式统计值"
      : categorical
        ? "独立轮次（目标负载见上方）"
        : LOAD_AXES[context.axis],
    yTitle: cells.find((cell) => cell.unit)?.unit ?? "",
    category: categorical || singleQuantiles,
    excluded: context.trials.length - usableTrials.length,
    stacked: kind === "stack",
  };
}

export function latencyThroughputChart(
  context: ChartContext,
  statistic: string,
): ResultChart {
  const cells: ChartCell[] = [];
  const traces: Data[] = context.trials.map((trial, index) => {
    const id = String(trial.trial_id);
    const throughput = metricRow(context.index, id, "workload_rps", "value");
    const latency = metricRow(context.index, id, "e2e", statistic);
    const cell: ChartCell = {
      trial: id,
      label: trialLabel(context, trial),
      load: loadDescription(trial),
      series: `E2E ${statistic.toUpperCase()}`,
      value: displayValue(latency),
      unit: displayUnit(latency),
      row: latency,
    };
    cells.push(
      {
        trial: id,
        label: cell.label,
        load: cell.load,
        series: "实测请求吞吐",
        value: displayValue(throughput),
        unit: displayUnit(throughput),
        row: throughput,
      },
      cell,
    );
    const x = displayValue(throughput);
    return {
      type: "scatter",
      mode: "markers",
      name: cell.label,
      x: [x],
      y: [x === null ? null : cell.value],
      customdata: [pointMeta(cell)],
      hovertemplate: `%{customdata[1]} · %{customdata[2]}<br>实测吞吐 %{x:.5g} req/s<br>${cell.series} %{y:.5g} ms<extra></extra>`,
      marker: {
        color: RESULT_COLORS[index % RESULT_COLORS.length],
        size: context.selected === id ? 16 : 12,
        opacity: !context.selected || context.selected === id ? 0.95 : 0.4,
        line: { color: CHART_INK, width: context.selected === id ? 2 : 0 },
      },
      showlegend: false,
    };
  });
  return {
    traces,
    cells,
    xTitle: "实测请求吞吐（req/s）",
    yTitle: "E2E（ms）",
    category: false,
    excluded: 0,
  };
}
