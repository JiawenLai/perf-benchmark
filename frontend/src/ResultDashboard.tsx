import { memo, Suspense, useEffect, useMemo, useRef, useState } from "react";
import type { Config, Layout, PlotMouseEvent } from "plotly.js";
import { type Row } from "./api";
import { stateLabel, windowLabel } from "./labels";
import Graph from "./PlotlyGraph";
import { CHART_THEME } from "./chart-theme";
import {
  availableAxes,
  formatResultNumber,
  indexMetrics,
  latencyThroughputChart,
  LOAD_AXES,
  loadDescription,
  metricChart,
  missingReason,
  RESULT_COLORS,
  type ChartContext,
  type LoadAxis,
  type ResultChart,
} from "./result-dashboard-model";
import "./result-dashboard.css";

const CONFIG: Partial<Config> = {
  responsive: true,
  displaylogo: false,
  scrollZoom: false,
  modeBarButtons: [
    ["toImage"],
    ["zoom2d", "pan2d", "autoScale2d", "resetScale2d"],
  ],
};

const FOCUS_CHARTS = [
  ["tradeoff", "吞吐与延迟"],
  ["requests", "请求吞吐"],
  ["tokens", "Token 吞吐"],
  ["ttft", "TTFT"],
  ["outcomes", "请求结果"],
  ["occupancy", "并发与等待队列"],
] as const;

const ResultFigure = memo(function ResultFigure({
  chart,
  identity,
  title,
  onTrial,
  height,
}: {
  chart: ResultChart;
  identity: string;
  title: string;
  onTrial?: (trial: string) => void;
  height: number;
}) {
  const container = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    if (!container.current) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setVisible(true);
          observer.disconnect();
        }
      },
      { rootMargin: "160px" },
    );
    observer.observe(container.current);
    return () => observer.disconnect();
  }, []);
  const layout = useMemo<Partial<Layout>>(
    () => ({
      ...CHART_THEME,
      autosize: true,
      height,
      uirevision: identity,
      margin:
        height < 200
          ? { l: 48, r: 12, t: 22, b: 36 }
          : { l: 57, r: 13, t: 38, b: 50 },
      xaxis: {
        ...CHART_THEME.xaxis,
        type: chart.category ? "category" : "linear",
        title: { text: chart.xTitle },
        automargin: true,
      },
      yaxis: {
        ...CHART_THEME.yaxis,
        title: { text: chart.yTitle },
        rangemode: "tozero",
        automargin: true,
      },
      barmode: chart.stacked ? "stack" : "group",
      bargap: 0.35,
      hovermode: "closest",
    }),
    [
      chart.category,
      chart.xTitle,
      chart.yTitle,
      chart.stacked,
      identity,
      height,
    ],
  );
  const click = (event: PlotMouseEvent) => {
    const data = event.points[0]?.customdata;
    if (Array.isArray(data) && typeof data[0] === "string") onTrial?.(data[0]);
  };
  return (
    <div
      className="result-figure"
      ref={container}
      role="group"
      aria-label={title}
      style={{ minHeight: height }}
    >
      {visible ? (
        <Suspense
          fallback={
            <div
              className="result-figure-placeholder"
              style={{ minHeight: height }}
            >
              加载图表…
            </div>
          }
        >
          <Graph
            data={chart.traces}
            layout={layout}
            config={CONFIG}
            useResizeHandler
            style={{ width: "100%", fontVariantNumeric: "tabular-nums" }}
            onClick={click}
          />
        </Suspense>
      ) : (
        <div
          className="result-figure-placeholder"
          style={{ minHeight: height }}
          aria-hidden="true"
        />
      )}
    </div>
  );
});

function ChartCard({
  title,
  subtitle,
  chart,
  identity,
  onTrial,
  span = 4,
  height = 224,
}: {
  title: string;
  subtitle: string;
  chart: ResultChart;
  identity: string;
  onTrial?: (trial: string) => void;
  span?: number;
  height?: number;
}) {
  const hasValues = chart.traces.some(
    (trace) =>
      "y" in trace &&
      Array.isArray(trace.y) &&
      trace.y.some((value) => typeof value === "number"),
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
                        {formatResultNumber(cell.value)}{" "}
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
  presentation?: "focus" | "support";
}) {
  const [requestedAxis, setRequestedAxis] = useState<LoadAxis | undefined>();
  const [statistic, setStatistic] = useState("p99");
  const [focus, setFocus] =
    useState<(typeof FOCUS_CHARTS)[number][0]>("tradeoff");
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
      index: indexMetrics(rows),
      labels: scopeLabels,
      selected: selectedTrial,
      axis,
    }),
    [trials, rows, scopeLabels, selectedTrial, axis],
  );
  const charts = useMemo(
    () => ({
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
          [
            { metric, statistic: "am", label: "Mean", color: RESULT_COLORS[0] },
            { metric, statistic: "p90", label: "P90", color: RESULT_COLORS[2] },
            { metric, statistic: "p99", label: "P99", color: RESULT_COLORS[1] },
          ],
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
    }),
    [context],
  );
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
          height={170}
        />
      </div>
    );
  if (presentation === "focus") {
    const chart = {
      tradeoff: {
        title: "吞吐与延迟",
        subtitle: "每个点为一个独立轮次 · 实测请求吞吐 × 请求总耗时",
        chart: tradeoff,
      },
      requests: {
        title: "请求吞吐",
        subtitle: "目标负载 → 实测 req/s · 重复轮次独立保留",
        chart: charts.requests,
      },
      tokens: {
        title: "Token 吞吐",
        subtitle: "输入与输出 · 同一正式统计窗口",
        chart: charts.tokens,
      },
      ttft: {
        title: "TTFT",
        subtitle: "首个有效输出 · Mean / P90 / P99 · ms",
        chart: charts.latency[0].chart,
      },
      outcomes: {
        title: "请求结果",
        subtitle: "成功 / 失败 / 取消 · 正式记录数",
        chart: charts.outcomes,
      },
      occupancy: {
        title: "并发与等待队列",
        subtitle: "时间加权统计 · 目标负载对照",
        chart: charts.occupancy,
      },
    }[focus];
    return (
      <div className="result-dashboard result-dashboard-focus">
        <div className="result-focus-controls">
          <label>
            主图
            <select
              value={focus}
              onChange={(event) => setFocus(event.target.value as typeof focus)}
            >
              {FOCUS_CHARTS.map(([value, title]) => (
                <option key={value} value={value}>
                  {title}
                </option>
              ))}
            </select>
          </label>
          {focus === "tradeoff" ? (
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
          ) : (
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
          )}
          <label title="联动关键结果与负载过程，图中保留全部轮次">
            当前轮次
            <select
              value={selectedTrial || ""}
              onChange={(event) => onTrial?.(event.target.value)}
            >
              <option value="">全部轮次</option>
              {trials.map((trial) => (
                <option
                  key={String(trial.trial_id)}
                  value={String(trial.trial_id)}
                >
                  {scopeLabels[String(trial.trial_id)] ??
                    String(trial.name ?? trial.trial_id)}
                </option>
              ))}
            </select>
          </label>
          <span className="result-focus-state">
            {trials.length} 个独立轮次 · {windowLabel(window)} ·{" "}
            {stateLabel(state ?? rows[0]?.state ?? "尚无统计")}
          </span>
        </div>
        <ChartCard
          key={focus}
          {...chart}
          identity={`${identity}:${focus}:${statistic}`}
          onTrial={onTrial}
          height={350}
        />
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
      <div className="result-load-points" aria-label="独立负载点">
        {trials.map((trial, index) => (
          <button
            key={String(trial.trial_id)}
            type="button"
            className={selectedTrial === trial.trial_id ? "selected" : ""}
            aria-pressed={selectedTrial === trial.trial_id}
            onClick={() => onTrial?.(String(trial.trial_id))}
            style={
              {
                "--point-color": RESULT_COLORS[index % RESULT_COLORS.length],
              } as React.CSSProperties
            }
          >
            <i aria-hidden="true" />
            <strong>
              {scopeLabels[String(trial.trial_id)] ??
                String(trial.name ?? trial.trial_id)}
            </strong>
            <span>{loadDescription(trial)}</span>
          </button>
        ))}
      </div>
      <div className="result-dashboard-section">
        <h2>负载与产出</h2>
        <p>对照目标负载与实际完成能力；相同负载的重复轮次独立保留。</p>
      </div>
      <div className="result-chart-grid">
        <ChartCard
          title="请求吞吐"
          subtitle="目标负载 → 实测 req/s"
          chart={charts.requests}
          identity={identity}
          onTrial={onTrial}
        />
        <ChartCard
          title="Token 吞吐"
          subtitle="输入与输出，采用同一正式统计窗口"
          chart={charts.tokens}
          identity={identity}
          onTrial={onTrial}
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
          />
        </div>
      </div>
      <div className="result-dashboard-section">
        <h2>请求延迟</h2>
        <p>Mean、P90、P99 来自正式统计；统一显示为 ms。</p>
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
            span={3}
          />
        ))}
      </div>
      <div className="result-dashboard-section">
        <h2>请求组成与执行结果</h2>
        <p>各轮次分别展示，保持 Token 用量、请求结果与观测覆盖的区别。</p>
      </div>
      <div className="result-chart-grid">
        <ChartCard
          title="每请求 Token"
          subtitle="输入 / 输出的均值，非累计 Token"
          chart={charts.tokenCounts}
          identity={identity}
          onTrial={onTrial}
        />
        <ChartCard
          title="请求结果"
          subtitle="成功、失败、取消的正式记录数"
          chart={charts.outcomes}
          identity={identity}
          onTrial={onTrial}
        />
        <ChartCard
          title="并发与等待队列"
          subtitle="时间加权统计值，对照目标负载"
          chart={charts.occupancy}
          identity={identity}
          onTrial={onTrial}
        />
        <ChartCard
          title="Token 缓存"
          subtitle="命中率与可观测覆盖分别展示；未观测不等于未命中"
          chart={charts.cache}
          identity={identity}
          onTrial={onTrial}
          span={6}
        />
        <ChartCard
          title="推测解码 · 代理估算"
          subtitle="从协议输出事件推导；不是服务端实测接受率"
          chart={charts.proxy}
          identity={identity}
          onTrial={onTrial}
          span={6}
        />
      </div>
    </div>
  );
}
