import { useMemo, useState } from "react";
import { type Row } from "./api";
import { stateLabel, windowLabel } from "./labels";
import D3Chart from "./D3Chart";
import {
  availableAxes,
  indexMetrics,
  latencyThroughputChart,
  LOAD_AXES,
  metricChart as buildMetricChart,
  missingReason,
  RESULT_COLORS,
  type ChartContext,
  type LoadAxis,
  type ResultChart,
} from "./result-dashboard-model";
import "./result-dashboard.css";
import { DEFAULT_DISPLAY, useDisplayPreferences } from "./display-preferences";
import ChartPages from "./ChartPages";
import { statisticLabel } from "./labels";
import { formatChartNumber } from "./chart-model";

const CHART_GROUPS = {
  "result-charts-latency": "请求延迟",
  "result-charts-load": "负载与产出",
  "result-charts-execution": "请求组成与执行结果",
};

function ResultFigure({
  chart,
  identity,
  title,
  onTrial,
  selectedTrial,
  height,
}: {
  chart: ResultChart;
  identity: string;
  title: string;
  onTrial?: (trial: string) => void;
  selectedTrial?: string;
  height: number;
}) {
  return (
    <D3Chart
      series={chart.series}
      identity={identity}
      title={title}
      xType={chart.category ? "category" : "number"}
      xLabel={chart.xTitle}
      yLabel={chart.yTitle}
      stacked={chart.stacked}
      height={height}
      selected={selectedTrial}
      onSelect={(p) => p.id && onTrial?.(p.id)}
    />
  );
}
function ChartCard({
  title,
  subtitle,
  chart,
  identity,
  onTrial,
  selectedTrial,
  span = 4,
  height = 224,
}: {
  title: string;
  subtitle: string;
  chart: ResultChart;
  identity: string;
  onTrial?: (trial: string) => void;
  selectedTrial?: string;
  span?: number;
  height?: number;
}) {
  const hasValues = chart.series.some((s) =>
    s.points.some((p) => p.y !== null && p.x !== null),
  );
  const reasons = [
    ...new Set(
      chart.cells
        .filter((cell) => cell.value === null)
        .map((cell) => missingReason(cell.row)),
    ),
  ];
  return (
    <section
      className={`result-chart-card result-chart-span-${span}`}
      aria-label={title}
    >
      <header>
        <h3>{title}</h3>
        <p>{subtitle}</p>
      </header>
      {hasValues ? (
        <ResultFigure
          chart={chart}
          identity={identity}
          title={title}
          onTrial={onTrial}
          selectedTrial={selectedTrial}
          height={height}
        />
      ) : (
        <div
          className="result-chart-empty"
          role="status"
          style={{ minHeight: height }}
        >
          <strong>暂无可绘制的正式数值</strong>
          <span>{reasons.join(" · ") || "尚未保存此项结果"}</span>
        </div>
      )}
      {chart.excluded > 0 && (
        <p className="result-chart-note">
          {chart.excluded}{" "}
          个轮次未记录此目标负载，未放入数值轴；可切换“独立轮次”查看。
        </p>
      )}
      <details className="result-chart-values">
        <summary>
          查看数值与来源{reasons.length > 0 ? " · 含不可用项" : ""}
        </summary>
        <div
          className="result-chart-table"
          tabIndex={0}
          role="region"
          aria-label={`${title}数值，可横向滚动`}
        >
          <table>
            <thead>
              <tr>
                <th>轮次 / 负载</th>
                <th>指标</th>
                <th>数值</th>
              </tr>
            </thead>
            <tbody>
              {chart.cells.map((cell, index) => (
                <tr key={`${cell.trial}-${cell.series}-${index}`}>
                  <th>
                    {cell.label}
                    <small>{cell.load}</small>
                  </th>
                  <td>{cell.series}</td>
                  <td
                    title={
                      cell.row
                        ? `原始值 ${
                            cell.row.availability === "available"
                              ? `${cell.row.value ?? "N/A"} ${cell.row.unit ?? ""}`
                              : "N/A"
                          } · ${cell.row.source ?? "未记录来源"} · ${stateLabel(cell.row.state)}`
                        : undefined
                    }
                  >
                    {cell.value === null ? (
                      <span className="result-chart-unavailable">
                        N/A<small>{missingReason(cell.row)}</small>
                      </span>
                    ) : (
                      <>
                        {formatChartNumber(cell.value)}{" "}
                        <small className="inline">{cell.unit}</small>
                      </>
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

export default function ResultDashboard({
  id,
  trials,
  rows,
  scopeLabels,
  selectedTrial,
  onTrial,
  window = "overall",
  state,
  presentation,
}: {
  id: string;
  trials: Row[];
  rows: Row[];
  scopeLabels: Record<string, string>;
  selectedTrial?: string;
  onTrial?: (trial: string) => void;
  window?: string;
  state?: string;
  presentation?: "support";
}) {
  const [requestedAxis, setRequestedAxis] = useState<LoadAxis | undefined>();
  const { preferences } = useDisplayPreferences();
  const preference = preferences.results;
  const customized =
    JSON.stringify(preference) !== JSON.stringify(DEFAULT_DISPLAY.results);
  const [statistic, setStatistic] = useState("p99");
  const axes = useMemo(() => availableAxes(trials), [trials]);
  const axis =
    presentation === "support"
      ? "trial"
      : requestedAxis && axes.includes(requestedAxis)
        ? requestedAxis
        : axes[0];
  const context = useMemo<ChartContext>(
    () => ({
      trials,
      index: indexMetrics(
        customized
          ? rows.filter((row) =>
              preference.metrics.includes(String(row.metric)),
            )
          : rows,
      ),
      labels: scopeLabels,
      selected: selectedTrial,
      axis,
    }),
    [
      trials,
      rows,
      scopeLabels,
      selectedTrial,
      axis,
      customized,
      preference.metrics.join(","),
    ],
  );
  const charts = useMemo(() => {
    const metricChart = (...args: Parameters<typeof buildMetricChart>) => {
      const [ctx, definitions, kind] = args;
      const selected = customized
        ? definitions
            .filter((entry) => preference.metrics.includes(entry.metric))
            .flatMap((entry) =>
              entry.statistic === "value" || kind === "quantiles"
                ? [entry]
                : preference.statistics.map((statistic) => ({
                    ...entry,
                    statistic,
                    label: entry.label.replace(
                      /Mean|均值/,
                      statisticLabel(statistic),
                    ),
                  })),
            )
        : definitions;
      return buildMetricChart(ctx, selected, kind);
    };
    return {
      requests: metricChart(context, [
        { metric: "workload_rps", statistic: "value", label: "实测请求吞吐" },
      ]),
      tokens: metricChart(context, [
        {
          metric: "workload_prompt",
          statistic: "value",
          label: "输入",
          color: RESULT_COLORS[1],
        },
        {
          metric: "workload_completion",
          statistic: "value",
          label: "输出",
          color: RESULT_COLORS[0],
        },
      ]),
      latency: ["ttft", "tpot", "itl", "e2e"].map((metric) => ({
        metric,
        chart: metricChart(
          context,
          preference.statistics.map((statistic, index) => ({
            metric,
            statistic,
            label: statisticLabel(statistic),
            color: RESULT_COLORS[index % RESULT_COLORS.length],
          })),
          "quantiles",
        ),
      })),
      tokenCounts: metricChart(
        context,
        [
          {
            metric: "input_tokens",
            statistic: "am",
            label: "输入 Mean",
            color: RESULT_COLORS[1],
          },
          {
            metric: "output_tokens",
            statistic: "am",
            label: "输出 Mean",
            color: RESULT_COLORS[0],
          },
        ],
        "bars",
      ),
      outcomes: metricChart(
        context,
        [
          {
            metric: "succeeded",
            statistic: "value",
            label: "成功",
            color: RESULT_COLORS[0],
          },
          {
            metric: "failed",
            statistic: "value",
            label: "失败",
            color: RESULT_COLORS[3],
          },
          {
            metric: "cancelled",
            statistic: "value",
            label: "取消",
            color: RESULT_COLORS[2],
          },
        ],
        "stack",
      ),
      cache: metricChart(
        context,
        [
          {
            metric: "token_cache_token_hit_rate",
            statistic: "value",
            label: "输入 Token 命中率",
            color: RESULT_COLORS[0],
          },
          {
            metric: "token_cache_observation_rate",
            statistic: "value",
            label: "可观测覆盖",
            color: RESULT_COLORS[4],
          },
          {
            metric: "prefix_cache_hit_rate",
            statistic: "value",
            label: "Prometheus 命中率",
            color: RESULT_COLORS[1],
          },
        ],
        "bars",
      ),
      proxy: metricChart(
        context,
        [
          {
            metric: "speculative_acceptance_proxy",
            statistic: "am",
            label: "代理估算 Mean",
            color: RESULT_COLORS[2],
          },
        ],
        "bars",
      ),
      occupancy: metricChart(context, [
        {
          metric: "actual_in_flight_concurrency",
          statistic: "value",
          label: "实测并发 TWM",
          color: RESULT_COLORS[0],
        },
        {
          metric: "request_pending_depth",
          statistic: "value",
          label: "等待队列 TWM",
          color: RESULT_COLORS[2],
        },
      ]),
    };
  }, [
    context,
    customized,
    preference.statistics.join(","),
    preference.metrics.join(","),
  ]);
  const tradeoff = useMemo(
    () => latencyThroughputChart(context, statistic),
    [context, statistic],
  );
  const identity = `${id}:${window}:${axis}`;
  if (!trials.length)
    return (
      <div className="result-dashboard-empty" role="status">
        尚未保存轮次结果。
      </div>
    );
  if (presentation === "support")
    return (
      <div className="result-dashboard result-dashboard-support">
        <ChartCard
          title="请求吞吐"
          subtitle={`${trials.length} 个独立轮次 · ${windowLabel(window)} · 实测 req/s`}
          chart={charts.requests}
          identity={identity}
          onTrial={onTrial}
          selectedTrial={selectedTrial}
          height={170}
        />
      </div>
    );
  if (customized) {
    const titles: Record<string, [string, string]> = {
      requests: ["请求吞吐", "目标负载 → 实测 req/s"],
      tokens: ["Token 吞吐", "输入与输出 · 正式统计窗口"],
      tokenCounts: ["每请求 Token", "每请求分布，非累计 Token"],
      outcomes: ["请求结果", "成功、失败、取消的正式记录数"],
      occupancy: ["并发与等待队列", "时间加权统计值"],
      cache: ["Token 缓存", "命中率与可观测覆盖分别展示"],
      proxy: ["推测解码 · 代理估算", "协议输出事件推导，非服务端实测接受率"],
    };
    const cards = Object.entries(titles)
      .filter(([key]) => preference.charts.includes(key))
      .flatMap(([key, [title, subtitle]]) => {
        const chart = charts[key as Exclude<keyof typeof charts, "latency">];
        return chart.series.length
          ? [
              <ChartCard
                key={key}
                title={title}
                subtitle={subtitle}
                chart={chart}
                identity={identity}
                onTrial={onTrial}
                selectedTrial={selectedTrial}
              />,
            ]
          : [];
      });
    if (preference.charts.includes("latency"))
      for (const { metric, chart } of charts.latency) {
        if (preference.metrics.includes(metric))
          cards.push(
            <ChartCard
              key={metric}
              title={metric.toUpperCase()}
              subtitle="所选统计值 · 正式统计 · ms"
              chart={chart}
              identity={identity}
              onTrial={onTrial}
              selectedTrial={selectedTrial}
            />,
          );
      }
    if (
      preference.charts.includes("tradeoff") &&
      preference.metrics.includes("e2e") &&
      preference.metrics.includes("workload_rps")
    ) {
      for (const stat of preference.statistics)
        cards.push(
          <ChartCard
            key={`tradeoff-${stat}`}
            title={`吞吐与延迟 · ${statisticLabel(stat)}`}
            subtitle="每个点为一个独立轮次"
            chart={latencyThroughputChart(context, stat)}
            identity={`${identity}:${stat}`}
            onTrial={onTrial}
            selectedTrial={selectedTrial}
          />,
        );
    }
    return (
      <div className="result-dashboard">
        <div className="result-dashboard-controls">
          <div>
            <strong>{trials.length} 个独立负载点</strong>
            <span>
              {windowLabel(window)} ·{" "}
              {stateLabel(state ?? rows[0]?.state ?? "尚无统计")}
            </span>
          </div>
          <label>
            负载横轴
            <select
              value={axis}
              onChange={(event) =>
                setRequestedAxis(event.target.value as LoadAxis)
              }
            >
              {axes.map((item) => (
                <option key={item} value={item}>
                  {LOAD_AXES[item]}
                </option>
              ))}
            </select>
          </label>
        </div>
        <ChartPages preference={preference} label="结果图表布局">
          {cards}
        </ChartPages>
      </div>
    );
  }
  return (
    <div className="result-dashboard">
      <div className="result-dashboard-controls">
        <div>
          <strong>{trials.length} 个独立负载点</strong>
          <span>
            {windowLabel(window)} ·{" "}
            {stateLabel(state ?? rows[0]?.state ?? "尚无统计")} ·
            每个点对应一个轮次
          </span>
        </div>
        <label>
          负载横轴
          <select
            value={axis}
            onChange={(event) =>
              setRequestedAxis(event.target.value as LoadAxis)
            }
          >
            {axes.map((item) => (
              <option key={item} value={item}>
                {LOAD_AXES[item]}
              </option>
            ))}
          </select>
        </label>
      </div>
      <nav className="result-chart-index" aria-label="图表分组">
        <span>图表分组</span>
        {Object.entries(CHART_GROUPS).map(([id, label]) => (
          <button
            key={id}
            type="button"
            onClick={() => {
              const heading = document.getElementById(id);
              heading?.focus({ preventScroll: true });
              heading?.scrollIntoView({ block: "start" });
            }}
          >
            {label}
          </button>
        ))}
      </nav>
      <div className="result-dashboard-section">
        <h2 id="result-charts-latency" tabIndex={-1}>
          {CHART_GROUPS["result-charts-latency"]}
        </h2>
        <p>各轮次的 Mean、P90、P99，单位为 ms。</p>
      </div>
      <div className="result-chart-grid result-latency-grid">
        {charts.latency.map(({ metric, chart }) => (
          <ChartCard
            key={metric}
            title={metric.toUpperCase()}
            subtitle={
              {
                ttft: "首个有效输出",
                tpot: "每个输出 Token",
                itl: "相邻输出事件间隔",
                e2e: "完整请求",
              }[metric] ?? metric
            }
            chart={chart}
            identity={identity}
            onTrial={onTrial}
            selectedTrial={selectedTrial}
            span={3}
          />
        ))}
      </div>
      <div className="result-dashboard-section">
        <h2 id="result-charts-load" tabIndex={-1}>
          {CHART_GROUPS["result-charts-load"]}
        </h2>
        <p>对照目标负载与实际完成能力；相同负载的重复轮次独立保留。</p>
      </div>
      <div className="result-chart-grid">
        <ChartCard
          title="请求吞吐"
          subtitle="目标负载 → 实测 req/s"
          chart={charts.requests}
          identity={identity}
          onTrial={onTrial}
          selectedTrial={selectedTrial}
        />
        <ChartCard
          title="Token 吞吐"
          subtitle="输入与输出，采用同一正式统计窗口"
          chart={charts.tokens}
          identity={identity}
          onTrial={onTrial}
          selectedTrial={selectedTrial}
        />
        <div className="result-chart-tradeoff result-chart-span-4">
          <label>
            延迟统计
            <select
              value={statistic}
              onChange={(event) => setStatistic(event.target.value)}
            >
              <option value="am">Mean</option>
              <option value="p90">P90</option>
              <option value="p99">P99</option>
            </select>
          </label>
          <ChartCard
            title="吞吐与延迟"
            subtitle="每个点为一个轮次，不推断容量或达标结论"
            chart={tradeoff}
            identity={`${identity}:${statistic}`}
            onTrial={onTrial}
            selectedTrial={selectedTrial}
          />
        </div>
      </div>
      <div className="result-dashboard-section">
        <h2 id="result-charts-execution" tabIndex={-1}>
          {CHART_GROUPS["result-charts-execution"]}
        </h2>
        <p>各轮次分别展示，保持 Token 用量、请求结果与观测覆盖的区别。</p>
      </div>
      <div className="result-chart-grid">
        <ChartCard
          title="每请求 Token"
          subtitle="输入 / 输出的均值，非累计 Token"
          chart={charts.tokenCounts}
          identity={identity}
          onTrial={onTrial}
          selectedTrial={selectedTrial}
        />
        <ChartCard
          title="请求结果"
          subtitle="成功、失败、取消的正式记录数"
          chart={charts.outcomes}
          identity={identity}
          onTrial={onTrial}
          selectedTrial={selectedTrial}
        />
        <ChartCard
          title="并发与等待队列"
          subtitle="时间加权统计值，对照目标负载"
          chart={charts.occupancy}
          identity={identity}
          onTrial={onTrial}
          selectedTrial={selectedTrial}
        />
        <ChartCard
          title="Token 缓存"
          subtitle="命中率与可观测覆盖分别展示；未观测不等于未命中"
          chart={charts.cache}
          identity={identity}
          onTrial={onTrial}
          selectedTrial={selectedTrial}
          span={6}
        />
        <ChartCard
          title="推测解码 · 代理估算"
          subtitle="从协议输出事件推导；不是服务端实测接受率"
          chart={charts.proxy}
          identity={identity}
          onTrial={onTrial}
          selectedTrial={selectedTrial}
          span={6}
        />
      </div>
    </div>
  );
}
