import { useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import type { Row } from "./api";
import { State } from "./components";
import D3Chart from "./D3Chart";
import {
  statisticStyle,
  type ChartRange,
  type ChartSeries,
} from "./chart-model";
import { metricLabel, statisticLabel, windowLabel } from "./labels";
import { LOAD_AXES, formatResultNumber } from "./result-dashboard-model";
import { axisValue, metricOptions, trialLoadAxis } from "./metric-options";
import { notify } from "./operation-feedback";
import "./workbench-analysis.css";

export default function MetricExplorer({
  rows,
  trials,
  params,
  onChange,
  id,
  controls,
}: {
  rows: Row[];
  trials: Row[];
  params: URLSearchParams;
  onChange: (values: Record<string, string>) => void;
  id?: string;
  controls?: ReactNode;
}) {
  const options = metricOptions(rows.filter((r) => r.scope === "trial")).filter(
    (o) => !["n", "eligible_n"].includes(o.statistic),
  );
  const metrics = [...new Set(options.map((o) => o.metric))];
  const metric =
    params.get("result_metric") ||
    (metrics.includes("ttft") ? "ttft" : metrics[0] || "");
  const choices = options.filter((o) => o.metric === metric);
  const requested = params.get("result_stats");
  const defaults = choices
    .filter((o) => ["value", "am", "p50", "p95"].includes(o.statistic))
    .map((o) => o.statistic);
  const stats = requested
    ? [...new Set(requested.split(",").filter(Boolean))]
    : defaults.length
      ? defaults
      : choices.slice(0, 1).map((o) => o.statistic);
  const axes = [
    ...new Set(trials.map(trialLoadAxis).filter((a) => a !== null)),
  ];
  const axis = axes.find((a) => a === params.get("load_axis")) ?? axes[0];
  const tableOnly = params.get("plot_view") === "table";
  const [search, setSearch] = useState("");
  const [columnSearch, setColumnSearch] = useState("");
  const [pinned, setPinned] = useState("");
  const [descending, setDescending] = useState(false);
  const [cursor, setCursor] = useState<number | null>(null);
  const [chartView, setChartView] = useState<{
    key: string;
    range: ChartRange;
  } | null>(null);
  const viewKey = `${axis}:${params.get("window")}`;
  const range = chartView?.key === viewKey ? chartView.range : undefined;
  const changeRange = (from: number, to: number) =>
    setChartView({ key: viewKey, range: [from, to] });
  const drawer = useRef<HTMLDialogElement>(null);
  const visible = trials
    .filter((t) => trialLoadAxis(t) === axis || trialLoadAxis(t) === null)
    .filter((t) =>
      `${t.name} ${t.trial_id}`.toLowerCase().includes(search.toLowerCase()),
    )
    .sort(
      (a, b) =>
        (axisValue(rows, a, "load:" + axis).value ?? Infinity) -
        (axisValue(rows, b, "load:" + axis).value ?? Infinity),
    );
  const selected = visible.find((t) => t.trial_id === pinned);
  const select = (trial: string) => {
    setPinned(trial);
    drawer.current?.showModal();
  };
  const columns = params.get("columns")?.split(",").filter(Boolean) ?? [
    ...new Set(["workload_rps:value", ...stats.map((s) => `${metric}:${s}`)]),
  ];
  const renderValue = (t: Row, key: string) => {
    const v = axisValue(rows, t, key);
    return v.value === null ? (
      <span className="muted" title={v.reason}>
        不可用：{v.reason}
      </span>
    ) : (
      <span title={`精确值：${v.value} ${v.unit}`}>
        {formatResultNumber(v.value)} <small>{v.unit}</small>
      </span>
    );
  };
  const makeSeries = (m: string, statistics: string[]): ChartSeries[] =>
    statistics.map((s) => ({
      id: `${m}:${s}`,
      label: statisticLabel(s),
      ...statisticStyle(s),
      kind: visible.some((t, i) =>
        visible
          .slice(0, i)
          .some(
            (other) =>
              axisValue(rows, other, "load:" + axis).value ===
              axisValue(rows, t, "load:" + axis).value,
          ),
      )
        ? "scatter"
        : "line",
      points: visible.map((t) => {
        const value = axisValue(rows, t, `${m}:${s}`);
        return {
          id: String(t.trial_id),
          label: String(t.name ?? t.trial_id),
          x: axisValue(rows, t, "load:" + axis).value,
          y: value.value,
          detail: value.value === null ? [value.reason] : [],
        };
      }),
    }));
  const unitSet = new Set(
    visible
      .flatMap((t) => stats.map((s) => axisValue(rows, t, `${metric}:${s}`)))
      .filter((v) => v.value !== null)
      .map((v) => v.unit),
  );
  const units = [...unitSet];
  const chartTitle = axis ? LOAD_AXES[axis] : "目标负载未记录";
  const selectedStats = [
    ...new Set([...choices.map((o) => o.statistic), ...stats]),
  ];
  const exportTable = () => {
    let url: string | undefined;
    try {
      const keys = ["load:" + axis, ...columns];
      const header = ["Trial", "状态", chartTitle, ...columns];
      const records = visible.map((t) => [
        String(t.name ?? t.trial_id),
        String(t.status),
        ...keys.map((key) => {
          const v = axisValue(rows, t, key);
          return v.value === null
            ? "不可用：" + v.reason
            : String(v.value) + " " + v.unit;
        }),
      ]);
      const quote = (value: string) =>
        '"' +
        (/^[=+@-]/.test(value) ? "'" : "") +
        value.replaceAll('"', '""') +
        '"';
      const csv = [header, ...records]
        .map((row) => row.map(quote).join(","))
        .join("\r\n");
      url = URL.createObjectURL(
        new Blob(["\uFEFF" + csv], { type: "text/csv;charset=utf-8" }),
      );
      const link = document.createElement("a");
      link.href = url;
      link.download = "trial-results.csv";
      link.click();
      notify.success("已发起表格下载");
    } catch {
      notify.error("表格导出失败", {
        description:
          "请在当前表格中重新点击导出；若仍无法下载，请检查浏览器的下载权限。",
      });
    } finally {
      if (url) {
        const downloadUrl = url;
        setTimeout(() => URL.revokeObjectURL(downloadUrl), 1000);
      }
    }
  };
  const toggle = (key: string, list: string[], name: string) =>
    onChange({
      [name]: (list.includes(key)
        ? list.filter((k) => k !== key)
        : [...list, key]
      ).join(","),
    });
  return (
    <section
      className="metric-explorer analysis-workbench"
      aria-label="自定义结果分析"
    >
      <header className="analysis-heading">
        <div>
          <h2>
            轮次汇总{" "}
            <small>
              {visible.length} 个独立 Trial ·{" "}
              {windowLabel(params.get("window") || "overall")}
            </small>
          </h2>
        </div>
        <div role="group" aria-label="分析展示方式">
          <button
            aria-pressed={!tableOnly}
            onClick={() => onChange({ plot_view: "chart" })}
          >
            图表与表格
          </button>
          <button
            aria-pressed={tableOnly}
            onClick={() => onChange({ plot_view: "table" })}
          >
            表格
          </button>
        </div>
      </header>
      <div className="analysis-toolbar">
        <label>
          目标负载
          <select
            aria-label="横轴负载"
            value={axis ?? ""}
            disabled={axes.length < 2}
            onChange={(e) => onChange({ load_axis: e.target.value })}
          >
            {!axes.length && <option value="">未记录</option>}
            {axes.map((a) => (
              <option key={a} value={a}>
                {LOAD_AXES[a]}
              </option>
            ))}
          </select>
        </label>
        <label>
          分析指标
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
        <details className="analysis-popover">
          <summary>统计值（{stats.length}）</summary>
          <fieldset>
            <legend>统计值（可多选）</legend>
            {selectedStats.map((s) => (
              <label key={s}>
                <input
                  type="checkbox"
                  aria-label={statisticLabel(s)}
                  checked={stats.includes(s)}
                  disabled={stats.length === 1 && stats.includes(s)}
                  onChange={() => toggle(s, stats, "result_stats")}
                />
                {statisticLabel(s)}
                {!choices.some((o) => o.statistic === s) &&
                  "（当前窗口未记录）"}
              </label>
            ))}
          </fieldset>
        </details>
        {controls}
      </div>
      {axes.length > 1 && (
        <p className="analysis-note">
          不同负载类型分开显示；切换横轴查看对应轮次。
        </p>
      )}
      {!tableOnly && (
        <div className="analysis-charts lp:grid lp:grid-cols-2 lp:gap-4">
          <section aria-label="请求吞吐趋势">
            <h3>
              请求吞吐 <small>req/s</small>
            </h3>
            <D3Chart
              height={220}
              title="请求吞吐"
              identity={`throughput:${axis}:${params.get("window")}`}
              series={makeSeries("workload_rps", ["value"])}
              xLabel={chartTitle}
              yLabel="req/s"
              range={range}
              onRange={changeRange}
              cursor={cursor}
              onCursor={setCursor}
              selected={pinned}
              onSelect={(p) => p.id && select(p.id)}
            />
          </section>
          <section aria-label="所选指标趋势">
            <h3>
              {metricLabel(metric)} <small>{units[0]}</small>
            </h3>
            {units.length > 1 ? (
              <p role="status">统计值单位不一致，请在表格中查看。</p>
            ) : (
              <D3Chart
                height={220}
                title={metricLabel(metric)}
                identity={`${metric}:${axis}:${params.get("window")}`}
                series={makeSeries(metric, stats)}
                xLabel={chartTitle}
                yLabel={units[0] ?? ""}
                range={range}
                onRange={changeRange}
                cursor={cursor}
                onCursor={setCursor}
                selected={pinned}
                onSelect={(p) => p.id && select(p.id)}
              />
            )}
          </section>
        </div>
      )}
      <div className="analysis-table-toolbar">
        <h3>
          Trial 明细 <small>{visible.length} 个轮次</small>
        </h3>
        <button type="button" onClick={exportTable}>
          导出表格
        </button>
        <label>
          搜索轮次
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="名称或轮次 ID"
          />
        </label>
        <details className="analysis-popover">
          <summary>配置列（{columns.length}）</summary>
          <div>
            <input
              aria-label="搜索结果列"
              value={columnSearch}
              onChange={(e) => setColumnSearch(e.target.value)}
              placeholder="搜索指标"
            />
            {[...new Set([...columns, ...options.map((o) => o.key)])]
              .filter((k) =>
                `${k} ${options.find((o) => o.key === k)?.label}`
                  .toLowerCase()
                  .includes(columnSearch.toLowerCase()),
              )
              .map((k) => (
                <label key={k}>
                  <input
                    type="checkbox"
                    checked={columns.includes(k)}
                    disabled={columns.length === 1 && columns.includes(k)}
                    onChange={() => toggle(k, columns, "columns")}
                  />
                  {options.find((o) => o.key === k)?.label ?? k}
                </label>
              ))}
          </div>
        </details>
      </div>
      <div className="table-scroll analysis-table">
        <table aria-label="Trial 正式结果">
          <caption>
            各 Trial 独立保留，不合并分位数；不可用值不补零，表格保留原因。
          </caption>
          <thead>
            <tr>
              <th>测试轮次</th>
              <th aria-sort={descending ? "descending" : "ascending"}>
                <button onClick={() => setDescending(!descending)}>
                  {chartTitle} {descending ? "↓" : "↑"}
                </button>
              </th>
              <th>状态</th>
              {columns.map((c) => (
                <th key={c}>{options.find((o) => o.key === c)?.label ?? c}</th>
              ))}
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            {(descending ? [...visible].reverse() : visible).map((t) => (
              <tr
                key={String(t.trial_id)}
                data-selected={pinned === t.trial_id}
              >
                <th scope="row">
                  <button onClick={() => select(String(t.trial_id))}>
                    {String(t.name ?? t.trial_id)}
                  </button>
                </th>
                <td>{renderValue(t, "load:" + axis)}</td>
                <td>
                  <State value={t.status} />
                </td>
                {columns.map((c) => (
                  <td key={c}>{renderValue(t, c)}</td>
                ))}
                <td>
                  {id && (
                    <Link
                      to={`/runs/${encodeURIComponent(id)}?panel=scene&trial=${encodeURIComponent(String(t.trial_id))}`}
                    >
                      查看过程
                    </Link>
                  )}
                </td>
              </tr>
            ))}
            {!visible.length && (
              <tr>
                <td colSpan={columns.length + 4}>没有匹配的轮次。</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <dialog
        ref={drawer}
        className="analysis-drawer"
        aria-label="选中轮次"
        onClose={() => setPinned("")}
        onClick={(e) => {
          if (e.target === e.currentTarget) drawer.current?.close();
        }}
      >
        {selected && (
          <>
            <header>
              <h2>{String(selected.name ?? selected.trial_id)}</h2>
              <button onClick={() => drawer.current?.close()}>关闭详情</button>
            </header>
            <State value={selected.status} />
            <p>
              {chartTitle}：{renderValue(selected, "load:" + axis)}
            </p>
            <dl>
              {columns.map((c) => (
                <div key={c}>
                  <dt>{options.find((o) => o.key === c)?.label ?? c}</dt>
                  <dd>{renderValue(selected, c)}</dd>
                </div>
              ))}
            </dl>
            {id && (
              <Link
                to={`/runs/${encodeURIComponent(id)}?panel=scene&trial=${encodeURIComponent(pinned)}`}
              >
                查看这个 Trial 的过程
              </Link>
            )}
            {id && (
              <Link
                to={`/runs/${encodeURIComponent(id)}/requests?trial=${encodeURIComponent(pinned)}`}
              >
                查看本轮全部请求
              </Link>
            )}
          </>
        )}
      </dialog>
    </section>
  );
}
