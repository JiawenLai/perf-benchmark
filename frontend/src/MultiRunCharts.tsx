import { Suspense, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import Graph from "./PlotlyGraph";
import { CHART_THEME } from "./chart-theme";
import { ChartBoundary } from "./components";
import { isRemovedMetric, metricLabel, statisticLabel } from "./labels";
import {
  LOAD_AXES,
  availableAxes,
  formatResultNumber,
  type LoadAxis,
} from "./result-dashboard-model";
import { multiRunChart, type ComparedRun } from "./multi-run-model";
import "./multi-run.css";

const AXES: Exclude<LoadAxis, "trial">[] = [
  "concurrency",
  "request_rate",
  "session_rate",
];
const PREFERRED = [
  "ttft",
  "tpot",
  "itl",
  "e2e",
  "workload_rps",
  "workload_completion",
  "input_tokens",
  "output_tokens",
  "total_cached_tokens",
];

export default function MultiRunCharts({ runs }: { runs: ComparedRun[] }) {
  const [axisChoice, setAxis] = useState<Exclude<LoadAxis, "trial"> | null>(
    null,
  );
  const axis =
    axisChoice ||
    AXES.find((key) =>
      availableAxes(runs.flatMap((run) => run.trials)).includes(key),
    ) ||
    "concurrency";
  const [metricChoice, setMetric] = useState("ttft");
  const [statChoice, setStatistic] = useState("p90");
  const metrics = useMemo(
    () =>
      [
        ...new Set(
          runs.flatMap((run) =>
            run.metrics
              .filter(
                (row) =>
                  row.scope === "trial" && !isRemovedMetric(String(row.metric)),
              )
              .map((row) => String(row.metric)),
          ),
        ),
      ].sort(
        (a, b) =>
          (PREFERRED.includes(a) ? PREFERRED.indexOf(a) : 99) -
            (PREFERRED.includes(b) ? PREFERRED.indexOf(b) : 99) ||
          a.localeCompare(b),
      ),
    [runs],
  );
  const metric = metrics.includes(metricChoice)
    ? metricChoice
    : metrics[0] || metricChoice;
  const statistics = useMemo(
    () => [
      ...new Set(
        runs.flatMap((run) =>
          run.metrics
            .filter((row) => row.scope === "trial" && row.metric === metric)
            .map((row) => String(row.statistic)),
        ),
      ),
    ],
    [runs, metric],
  );
  const statistic = statistics.includes(statChoice)
    ? statChoice
    : statistics.includes("am")
      ? "am"
      : statistics[0] || statChoice;
  const chart = useMemo(
    () => multiRunChart(runs, axis, metric, statistic),
    [runs, axis, metric, statistic],
  );
  return (
    <section className="panel multi-run-charts" aria-label="跨 Run 负载对照">
      <div className="panel-head">
        <div>
          <h2>负载与最终结果</h2>
          <p className="muted">
            每个点是一个 Trial；颜色区分 Run，同一负载的重复测试保留独立点。
          </p>
        </div>
        <span className="multi-run-window">
          整体窗口 · {chart.cells.length} 个轮次
        </span>
      </div>
      <div className="multi-run-controls">
        <label>
          目标负载
          <select
            aria-label="对照图目标负载"
            value={axis}
            onChange={(e) =>
              setAxis(e.target.value as Exclude<LoadAxis, "trial">)
            }
          >
            {AXES.map((key) => (
              <option key={key} value={key}>
                {LOAD_AXES[key]}
              </option>
            ))}
          </select>
        </label>
        <label>
          指标
          <select
            aria-label="对照图指标"
            value={metric}
            disabled={!metrics.length}
            onChange={(e) => setMetric(e.target.value)}
          >
            {metrics.map((key) => (
              <option key={key} value={key}>
                {metricLabel(key)}
              </option>
            ))}
          </select>
        </label>
        <label>
          统计值
          <select
            aria-label="对照图统计值"
            value={statistic}
            disabled={!statistics.length}
            onChange={(e) => setStatistic(e.target.value)}
          >
            {statistics.map((key) => (
              <option key={key} value={key}>
                {statisticLabel(key)}
              </option>
            ))}
          </select>
        </label>
      </div>
      <p className="multi-run-note">
        这里只对照已记录的数据。测试条件与负载是否可比，请在下方选择一组基准和候选后检查。
      </p>
      {runs.some((run) =>
        run.metrics.some((row) => row.state && row.state !== "final"),
      ) && (
        <p className="notice">
          包含部分统计，仅代表已提交的数据。请结合测试状态及下方比较依据判断。
        </p>
      )}
      {chart.figures.length > 1 && (
        <p className="notice">统计单位不同，已分图展示。</p>
      )}
      <ChartBoundary
        key={runs.map((run) => run.id).join(",") + metric + statistic + axis}
      >
        <Suspense fallback={<div className="empty">正在加载对照图…</div>}>
          {chart.figures.map((figure) => (
            <div
              className="multi-run-figure"
              key={figure.unit}
              aria-label={`${metricLabel(metric)} ${statisticLabel(statistic)} (${figure.unit})`}
            >
              <Graph
                data={figure.traces}
                layout={{
                  ...CHART_THEME,
                  autosize: true,
                  height: 340,
                  margin: { l: 65, r: 20, t: 65, b: 58 },
                  xaxis: {
                    ...CHART_THEME.xaxis,
                    title: { text: LOAD_AXES[axis] },
                    type: "linear",
                    rangemode: "tozero",
                  },
                  yaxis: {
                    ...CHART_THEME.yaxis,
                    title: {
                      text: `${metricLabel(metric)} · ${statisticLabel(statistic)} (${figure.unit || "无单位"})`,
                    },
                    rangemode: "tozero",
                  },
                  legend: { ...CHART_THEME.legend, y: 1.05 },
                  uirevision:
                    axis +
                    metric +
                    statistic +
                    runs.map((run) => run.id).join(","),
                }}
                config={{
                  responsive: true,
                  displaylogo: false,
                  scrollZoom: false,
                  modeBarButtonsToRemove: ["lasso2d", "select2d"],
                }}
                useResizeHandler
                style={{ width: "100%", height: 340 }}
              />
            </div>
          ))}
        </Suspense>
      </ChartBoundary>
      {!chart.figures.length && (
        <div className="empty">
          当前负载与指标组合没有可绘制的最终统计值。可切换目标负载、指标或统计值。
        </div>
      )}
      {!!chart.missing.length && (
        <p className="multi-run-missing">
          {chart.missing.length} 个轮次缺少目标负载或统计值，未绘制为
          0；具体原因见各轮次数据。
        </p>
      )}
      <details className="multi-run-data">
        <summary>各轮次数据与缺失原因（{chart.cells.length}）</summary>
        <div className="table-scroll">
          <table aria-label="跨 Run 各轮次统计">
            <thead>
              <tr>
                <th>测试任务 / 轮次</th>
                <th>目标负载</th>
                <th>
                  {metricLabel(metric)} · {statisticLabel(statistic)}
                </th>
              </tr>
            </thead>
            <tbody>
              {chart.cells.map((cell) => (
                <tr key={cell.runId + cell.trialId}>
                  <td>
                    <Link
                      to={`/runs/${encodeURIComponent(cell.runId)}?panel=results&trial=${encodeURIComponent(cell.trialId)}`}
                    >
                      {cell.runLabel}
                    </Link>
                    <small>
                      {cell.trialLabel} · {cell.runId.slice(-8)}
                    </small>
                  </td>
                  <td>{cell.load}</td>
                  <td>
                    {cell.value === null
                      ? cell.reason
                      : `${formatResultNumber(cell.value)} ${cell.unit}`}
                    {cell.value !== null && cell.reason && (
                      <small>{cell.reason}</small>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  );
}
