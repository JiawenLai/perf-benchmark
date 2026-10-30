import { Suspense, useState } from "react";
import type { Data, Layout, PlotMouseEvent } from "plotly.js";
import type { Row } from "./api";
import Graph from "./PlotlyGraph";
import { CHART_THEME } from "./chart-theme";
import { metricLabel, statisticLabel } from "./labels";
import {
  LOAD_AXES,
  formatResultNumber,
  RESULT_COLORS,
} from "./result-dashboard-model";
import { axisValue, metricOptions, trialLoadAxis } from "./metric-options";
import "./metric-explorer.css";

export default function MetricExplorer({
  rows,
  trials,
  params,
  onChange,
}: {
  rows: Row[];
  trials: Row[];
  params: URLSearchParams;
  onChange: (values: Record<string, string>) => void;
}) {
  const options = metricOptions(rows.filter((r) => r.scope === "trial")).filter(
    (o) => !["n", "eligible_n"].includes(o.statistic),
  );
  const metrics = [...new Set(options.map((o) => o.metric))];
  const metric =
    params.get("result_metric") ||
    (metrics.includes("e2e") ? "e2e" : metrics[0] || "");
  const choices = options
    .filter((o) => o.metric === metric)
    .sort((a, b) =>
      a.statistic.localeCompare(b.statistic, "en", { numeric: true }),
    );
  const requested = params.get("result_stats");
  const statistics = requested
    ? [...new Set(requested.split(",").filter(Boolean))]
    : choices
        .filter((o) => ["value", "am", "p50", "p99"].includes(o.statistic))
        .map((o) => o.statistic);
  const selectedStats = statistics.length
    ? statistics
    : choices.slice(0, 1).map((o) => o.statistic);
  const displayedChoices = [
    ...choices,
    ...selectedStats
      .filter((s) => !choices.some((o) => o.statistic === s))
      .map((statistic) => ({ key: `${metric}:${statistic}`, statistic })),
  ];
  const axes = [
    ...new Set(trials.map(trialLoadAxis).filter((a) => a !== null)),
  ];
  const axis = axes.find((a) => a === params.get("load_axis")) ?? axes[0];
  const table = params.get("plot_view") === "table";
  const [search, setSearch] = useState("");
  const [toolsOpen, setToolsOpen] = useState(false);
  const [pinned, setPinned] = useState("");
  const [descending, setDescending] = useState(false);
  const points = trials
    .filter((t) => trialLoadAxis(t) === axis)
    .map((t) => ({
      id: String(t.trial_id),
      name: String(t.name ?? t.trial_id),
      x: axisValue(rows, t, "load:" + axis),
      values: selectedStats.map((s) => axisValue(rows, t, metric + ":" + s)),
    }))
    .filter((p) =>
      (p.name + " " + p.id).toLowerCase().includes(search.toLowerCase()),
    )
    .sort((a, b) => (a.x.value ?? Infinity) - (b.x.value ?? Infinity));
  const units = new Set(
    points.flatMap((p) =>
      p.values.filter((v) => v.value !== null).map((v) => v.unit),
    ),
  );
  const compatible = units.size <= 1;
  const usable = points.filter(
    (p) => p.x.value !== null && p.values.some((v) => v.value !== null),
  );
  const unit = [...units][0] || "";
  const traces: Data[] = compatible
    ? selectedStats.map((s, i) => ({
        type: "scatter",
        mode: "lines+markers",
        connectgaps: false,
        name: statisticLabel(s),
        x: points.map((p) => p.x.value),
        y: points.map((p) => p.values[i].value),
        customdata: points.map((p) => p.id),
        text: points.map((p) => p.name),
        line: { color: RESULT_COLORS[i % RESULT_COLORS.length], width: 2 },
        marker: { size: points.map((p) => (pinned === p.id ? 13 : 8)) },
        hovertemplate:
          "%{text}<br>" +
          (axis ? LOAD_AXES[axis] : "目标负载") +
          ": %{x}<br>%{fullData.name}: %{y:.5g} " +
          unit +
          "<extra></extra>",
      }))
    : [];
  const layout: Partial<Layout> = {
    ...CHART_THEME,
    autosize: true,
    height: 360,
    margin: { l: 60, r: 20, t: 25, b: 70 },
    uirevision: [
      axis,
      metric,
      selectedStats.join(","),
      params.get("window"),
    ].join("/"),
    xaxis: {
      ...CHART_THEME.xaxis,
      ...(points.length <= 12
        ? {
            tickmode: "array" as const,
            tickvals: [
              ...new Set(
                points
                  .map((p) => p.x.value)
                  .filter((v): v is number => v !== null),
              ),
            ],
          }
        : {}),
      title: { text: axis ? LOAD_AXES[axis] : "目标负载未记录" },
      automargin: true,
    },
    yaxis: {
      ...CHART_THEME.yaxis,
      rangemode: "tozero",
      title: { text: metricLabel(metric) + (unit ? " (" + unit + ")" : "") },
      automargin: true,
    },
    legend: { orientation: "h", y: -0.3 },
    hovermode: "closest",
  };
  const format = (v: ReturnType<typeof axisValue>) =>
    v.value === null
      ? "不可用：" + v.reason
      : formatResultNumber(v.value) + " " + v.unit;
  const selected = points.find((p) => p.id === pinned);
  return (
    <section className="metric-explorer" aria-label="自定义结果分析">
      <header className="metric-explorer-heading">
        <div>
          <h2>轮次汇总</h2>
          <p>
            汇总全部
            Trial；每个点为该轮次已保存的统计值，每条线为一个统计值。不合并不同轮次的分位数。
          </p>
        </div>
        <div
          className="metric-view-switch"
          role="group"
          aria-label="分析展示方式"
        >
          <button
            aria-pressed={!table}
            onClick={() => onChange({ plot_view: "chart" })}
          >
            图表
          </button>
          <button
            aria-pressed={table}
            onClick={() => onChange({ plot_view: "table" })}
          >
            表格
          </button>
        </div>
      </header>
      <div className="trial-result-controls">
        <label>
          横轴 · 目标负载
          <select
            aria-label="横轴负载"
            value={axis ?? ""}
            disabled={axes.length < 2}
            onChange={(e) => onChange({ load_axis: e.target.value })}
          >
            {!axes.length && <option value="">未记录目标负载</option>}
            {axes.map((a) => (
              <option key={a} value={a}>
                {LOAD_AXES[a]}
              </option>
            ))}
          </select>
        </label>
        <label>
          纵轴指标
          <select
            aria-label="纵轴指标"
            value={metric}
            onChange={(e) =>
              onChange({ result_metric: e.target.value, result_stats: "" })
            }
          >
            {!metrics.includes(metric) && (
              <option value={metric}>当前未记录</option>
            )}
            {metrics.map((m) => (
              <option key={m} value={m}>
                {metricLabel(m)}
              </option>
            ))}
          </select>
        </label>
        <fieldset className="result-statistics">
          <legend>统计值（可多选）</legend>
          {displayedChoices.map((o) => (
            <label key={o.key}>
              <input
                type="checkbox"
                aria-label={statisticLabel(o.statistic)}
                checked={selectedStats.includes(o.statistic)}
                disabled={
                  selectedStats.length === 1 &&
                  selectedStats.includes(o.statistic)
                }
                onChange={(e) =>
                  onChange({
                    result_stats: (e.target.checked
                      ? [...selectedStats, o.statistic]
                      : selectedStats.filter((s) => s !== o.statistic)
                    ).join(","),
                  })
                }
              />
              {statisticLabel(o.statistic)}
              {!choices.some((choice) => choice.statistic === o.statistic) &&
                "（当前窗口未记录）"}
            </label>
          ))}
        </fieldset>
      </div>
      {axes.length > 1 && <p>不同负载类型分开显示；切换横轴查看对应轮次。</p>}
      <div className="metric-explorer-filter">
        <label>
          搜索轮次
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="名称或轮次 ID"
          />
        </label>
        <span>
          {usable.length} / {points.length} 个轮次有可用结果
        </span>
      </div>
      {!compatible && <p role="status">统计值单位不一致，请在表格中查看。</p>}
      {points.some((p) => p.values.some((v) => v.value === null)) && (
        <p role="status">未计算或不可用的统计值不补零，表格保留原因。</p>
      )}
      {!points.length ? (
        <p className="empty">没有匹配且已记录目标负载的轮次。</p>
      ) : table ? (
        <div className="table-scroll">
          <table>
            <caption>各 Trial 独立汇总，使用后端正式统计窗口。</caption>
            <thead>
              <tr>
                <th>测试轮次</th>
                <th aria-sort={descending ? "descending" : "ascending"}>
                  <button onClick={() => setDescending(!descending)}>
                    {axis ? LOAD_AXES[axis] : "目标负载"}{" "}
                    {descending ? "↓" : "↑"}
                  </button>
                </th>
                {selectedStats.map((s) => (
                  <th key={s}>
                    {metricLabel(metric)} · {statisticLabel(s)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {(descending ? [...points].reverse() : points).map((p) => (
                <tr key={p.id}>
                  <th scope="row">
                    <button onClick={() => setPinned(p.id)}>{p.name}</button>
                  </th>
                  <td>{format(p.x)}</td>
                  {p.values.map((v, i) => (
                    <td key={selectedStats[i]}>{format(v)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : usable.length && compatible ? (
        <Suspense fallback={<div className="empty">加载图表…</div>}>
          <button
            className="chart-tools-toggle"
            type="button"
            aria-pressed={toolsOpen}
            onClick={() => setToolsOpen(!toolsOpen)}
          >
            图表工具
          </button>
          <Graph
            data={traces}
            layout={layout}
            config={{
              responsive: true,
              displaylogo: false,
              scrollZoom: false,
              displayModeBar: toolsOpen,
            }}
            style={{ width: "100%" }}
            onClick={(e: PlotMouseEvent) => {
              const id = e.points[0]?.customdata;
              if (typeof id === "string") setPinned(id);
            }}
          />
        </Suspense>
      ) : (
        <p className="empty">当前轮次尚无可绘制的正式结果。</p>
      )}
      {selected && (
        <aside className="metric-point-detail" aria-label="选中轮次">
          <strong>{selected.name}</strong>
          <span>{format(selected.x)}</span>
          {selected.values.map((v, i) => (
            <span key={selectedStats[i]}>
              {statisticLabel(selectedStats[i])}：{format(v)}
            </span>
          ))}
          <button onClick={() => setPinned("")}>关闭详情</button>
        </aside>
      )}
    </section>
  );
}
