import { lazy, Suspense, useEffect, useMemo, useRef, useState } from "react";
import { numeric, path, terminal, text, useRead, type Row } from "./api";
import { ChartBoundary, ErrorMessage, State, Updated } from "./components";
import { metricHelp, metricLabel, reasonLabel, statisticLabel } from "./labels";
import {
  displayUnit,
  displayValue,
  formatResultNumber,
} from "./result-dashboard-model";
import type { SceneObservation } from "./Plot";
import { useSceneLoadView } from "./SceneLoadView";
import LoadSchedule from "./LoadSchedule";
import "./run-scene.css";
import { useDisplayPreferences } from "./display-preferences";
import ChartPages from "./ChartPages";

const Plot = lazy(() => import("./Plot"));
const scalarSeries = new Set([
  "workload_prompt",
  "workload_completion",
  "workload_total",
  "actual_in_flight_concurrency",
  "offered_rps",
  "admitted_rps",
  "completed_rps",
  "pre_output_concurrency",
  "output_concurrency",
]);
const chartGroups = [
  { id: "latency", label: "请求延迟", metrics: ["ttft", "tpot", "itl", "e2e"] },
  {
    id: "tokens",
    label: "Token 与吞吐",
    metrics: [
      "input_tokens",
      "output_tokens",
      "workload_prompt",
      "workload_completion",
      "workload_total",
    ],
  },
  {
    id: "throughput",
    label: "执行速度与并发",
    metrics: [
      "prefill_throughput",
      "decode_throughput",
      "actual_in_flight_concurrency",
      "pre_output_concurrency",
      "output_concurrency",
      "offered_rps",
      "admitted_rps",
      "completed_rps",
    ],
  },
  {
    id: "cache",
    label: "缓存与投机 · 代理估算",
    metrics: [
      "output_tokens_per_event_estimate",
      "speculative_acceptance_proxy",
    ],
  },
] as const;

interface SeriesProps {
  id: string;
  params: URLSearchParams;
  scopeLabels?: Record<string, string>;
  onRange?: (from: number, to: number) => void;
  onCursor?: (at: number | null) => void;
  cursor?: number | null;
}

interface LoadViewProps extends SeriesProps {
  active?: boolean;
  trials?: Row[];
  paused?: boolean;
}

function observationIsActive(
  active: boolean,
  trials: Row[],
  params: URLSearchParams,
) {
  const selected = trials.find(
    (trial) => trial.trial_id === params.get("trial"),
  );
  return active && (!selected || !terminal(selected.status));
}

function LoadDetails({
  id,
  trials,
  params,
  paused,
  observation,
}: {
  id: string;
  trials: Row[];
  params: URLSearchParams;
  paused: boolean;
  observation?: SceneObservation;
}) {
  const [open, setOpen] = useState(false);
  const selected = params.get("trial");
  const trial = selected
    ? trials.find((row) => row.trial_id === selected)
    : trials.length === 1
      ? trials[0]
      : undefined;
  if (!trial)
    return trials.some((row) => row.load_schedule) ? (
      <p className="muted">选择一个测试轮次，查看对应的负载计划与保持统计。</p>
    ) : null;
  if (!trial.load_schedule) return null;
  return (
    <details
      className="scene-load-details"
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>负载曲线与保持统计</summary>
      {open && (
        <LoadSchedule
          id={id}
          trials={trials}
          selectedTrial={text(trial.trial_id)}
          paused={paused}
          observation={observation}
          embedded
        />
      )}
    </details>
  );
}

function MetricSelect({
  value,
  onChange,
  label,
}: {
  value: string;
  onChange: (metric: string) => void;
  label: string;
}) {
  return (
    <select
      aria-label={label}
      value={value}
      onChange={(event) => onChange(event.target.value)}
    >
      {chartGroups.map((group) => (
        <optgroup key={group.id} label={group.label}>
          {group.metrics.map((metric) => (
            <option key={metric} value={metric}>
              {metricLabel(metric)}
            </option>
          ))}
        </optgroup>
      ))}
    </select>
  );
}

function StatisticsSelect({
  value,
  onChange,
  label,
  scalar = false,
  hmAllowed = false,
}: {
  value: string;
  onChange: (statistics: string) => void;
  label: string;
  scalar?: boolean;
  hmAllowed?: boolean;
}) {
  return (
    <select
      aria-label={label}
      value={scalar ? "value" : value}
      disabled={scalar}
      onChange={(event) => onChange(event.target.value)}
    >
      {scalar && <option value="value">数值</option>}
      {!scalar &&
        !["am,p99", "am,p50,p90,p95,p99", "am", "p90", "p99", "hm"].includes(
          value,
        ) && (
          <option value={value}>
            {value.split(",").map(statisticLabel).join(" + ")}
          </option>
        )}
      <option value="am,p99">Mean + P99</option>
      <option value="am,p50,p90,p95,p99">全部分位</option>
      <option value="am">Mean</option>
      <option value="p90">P90</option>
      <option value="p99">P99</option>
      {hmAllowed && <option value="hm">HM（调和平均）</option>}
    </select>
  );
}

function recordedTime(times: number[], at: number) {
  let low = 0;
  let high = times.length;
  while (low < high) {
    const middle = (low + high) >>> 1;
    if (times[middle] <= at) low = middle + 1;
    else high = middle;
  }
  return low ? times[low - 1] : null;
}

function briefStatistic(value: string) {
  return value === "am"
    ? "Mean"
    : /^p\d+$/.test(value)
      ? value.toUpperCase()
      : statisticLabel(value);
}

function displayValueText(row: Row) {
  const raw = row.value_text;
  if (typeof raw !== "string" || row.availability !== "available")
    return undefined;
  const places = row.unit === "s" ? 3 : row.unit === "ratio" ? 2 : 0;
  if (!places) return raw;
  // Shift the persisted decimal so converting units cannot round its digits.
  const match = /^(-?)(\d+)(?:\.(\d+))?(?:e([+-]?\d+))?$/i.exec(raw);
  if (!match) return undefined;
  const [, sign, whole, fraction = "", exponent] = match;
  if (exponent !== undefined) {
    const power = Number(exponent) + places;
    return raw.split(/e/i)[0] + (power === 0 ? "" : `e${power}`);
  }
  const digits = (whole + fraction).padEnd(whole.length + places, "0");
  const split = whole.length + places;
  const integer = digits.slice(0, split).replace(/^0+(?=\d)/, "");
  const decimal = digits.slice(split);
  return sign + integer + (decimal ? `.${decimal}` : "");
}

function MetricPanel({
  id,
  params,
  scopeLabels,
  onRange,
  onCursor,
  cursor,
  metric,
  onMetric,
  statistics,
  onStatistics,
  index,
  preview = false,
  observation,
}: SeriesProps & {
  metric: string;
  onMetric: (metric: string) => void;
  statistics: string;
  onStatistics?: (statistics: string) => void;
  index?: number;
  preview?: boolean;
  observation?: SceneObservation;
}) {
  const container = useRef<HTMLElement>(null);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    if (!container.current) return;
    const observer = new IntersectionObserver(
      (entries) => {
        setVisible(entries.some((entry) => entry.isIntersecting));
      },
      { rootMargin: "160px" },
    );
    observer.observe(container.current);
    return () => observer.disconnect();
  }, []);
  const scalar = scalarSeries.has(metric);
  const hmAllowed =
    metric === "prefill_throughput" || metric === "decode_throughput";
  const selectedStatistics = hmAllowed
    ? statistics
    : statistics
        .split(",")
        .filter((name) => name !== "hm")
        .join(",") || "am";
  const statistic = scalar ? "value" : selectedStatistics;
  const result = useRead(
    visible
      ? path(id, "series", {
          trial: params.get("trial") || undefined,
          from: params.get("from") || undefined,
          to: params.get("to") || undefined,
          metric,
          statistics: statistic,
        })
      : null,
    visible,
  );
  const rows = useMemo<Row[]>(
    () =>
      (result.data?.items ?? []).map((row) => ({
        ...row,
        value: displayValue(row),
        value_text: displayValueText(row),
        unit: displayUnit(row),
      })),
    [result.data?.items],
  );
  const buckets = useMemo(() => {
    const byTime = new Map<number, Row[]>();
    for (const row of rows) {
      const time = numeric(row.time);
      if (time === null) continue;
      if (!byTime.has(time)) byTime.set(time, []);
      byTime.get(time)!.push(row);
    }
    return { byTime, times: [...byTime.keys()].sort((a, b) => a - b) };
  }, [rows]);
  const cursorTime = observation
    ? recordedTime(buckets.times, observation.at)
    : null;
  const currentRows =
    observation && cursorTime !== null
      ? (buckets.byTime.get(cursorTime) ?? []).filter((row) => {
          const end = numeric(row.end_time);
          return end !== null && observation.at < end;
        })
      : [];
  const currentTime = currentRows.length ? cursorTime : null;
  const bucketed = metric.startsWith("workload_");
  const title = metricLabel(metric);
  const basis = bucketed
    ? "响应完成时间 · 10 秒桶"
    : metric === "actual_in_flight_concurrency"
      ? "时间加权并发 · 10 秒桶"
      : "请求开始时间 · 10 秒桶";
  return (
    <section
      ref={container}
      className={preview ? "scene-metric-preview" : "scene-monitor-card"}
      aria-label={preview ? "更多性能趋势" : title + "监控"}
      data-metric={metric}
      data-visible={visible}
    >
      <div className="scene-preview-controls">
        <label>
          <span>
            {preview ? "指标" : String((index ?? 0) + 1).padStart(2, "0")}
          </span>
          <MetricSelect
            label={preview ? "现场指标" : "监控指标 " + ((index ?? 0) + 1)}
            value={metric}
            onChange={onMetric}
          />
        </label>
        {onStatistics && (
          <label>
            统计
            <StatisticsSelect
              label="分布曲线"
              value={statistic}
              onChange={onStatistics}
              scalar={scalar}
              hmAllowed={hmAllowed}
            />
          </label>
        )}
        <details className="scene-preview-notes">
          <summary aria-label={title + "口径"}>口径</summary>
          <div>
            <strong>{title}</strong>
            <State value={result.data?.state ?? "未取得"} />
            <p>{basis}</p>
            <p>
              {bucketed
                ? "按响应完成时间归桶，每个固定 10 秒桶内已完成请求的 Token 总量 / 10 秒；不是逐 Token 到达速率。"
                : metric === "actual_in_flight_concurrency"
                  ? "已记录的请求占用事实在每个 10 秒桶中的时间加权均值，不代表瞬时峰值。"
                  : metricHelp(metric)}
            </p>
            <p>框选只筛选时段，不重算正式汇总。缓存汇总和代理估算分别查看。</p>
            <Updated time={result.dataUpdatedAt} stale={!!result.error} />
          </div>
        </details>
      </div>
      {observation && (
        <div
          className="scene-cursor-values"
          role="group"
          aria-label={title + "游标采样值"}
        >
          <span className="scene-cursor-bucket">
            记录桶
            {currentTime !== null && (
              <time dateTime={new Date(currentTime).toISOString()}>
                {new Date(currentTime).toISOString().slice(11, 19)} UTC
              </time>
            )}
          </span>
          {currentRows.length ? (
            currentRows.map((row) => (
              <span
                className="scene-cursor-value"
                key={[row.series, row.time, row.value, row.availability].join(
                  "-",
                )}
                title={
                  (scopeLabels?.[text(row.scope_id)] ?? text(row.scope_id)) +
                  " · " +
                  statisticLabel(text(row.statistic))
                }
              >
                <small>
                  {scopeLabels?.[text(row.scope_id)] ?? text(row.scope_id)} ·{" "}
                  {briefStatistic(text(row.statistic))}
                </small>
                {row.availability === "available" &&
                numeric(row.value) !== null ? (
                  <strong>
                    {formatResultNumber(numeric(row.value)!)}{" "}
                    <i>{text(row.unit)}</i>
                  </strong>
                ) : (
                  <strong
                    title={reasonLabel(row.reason ?? row.unavailable_reason)}
                    aria-label={
                      "N/A，" +
                      reasonLabel(row.reason ?? row.unavailable_reason)
                    }
                  >
                    N/A
                  </strong>
                )}
              </span>
            ))
          ) : (
            <span className="scene-cursor-missing">该 10 秒桶无记录</span>
          )}
        </div>
      )}
      <ErrorMessage error={result.error} />
      {!visible ? (
        <div className="scene-preview-empty" aria-hidden="true">
          滚动至此处读取趋势
        </div>
      ) : result.isPending ? (
        <div className="scene-preview-empty" role="status">
          正在读取已采集的趋势…
        </div>
      ) : (
        <ChartBoundary>
          <Suspense
            fallback={
              <div className="scene-preview-empty" role="status">
                正在加载图表…
              </div>
            }
          >
            <Plot
              rows={rows}
              title={title}
              identity={[
                id,
                metric,
                params.get("trial"),
                params.get("from"),
                params.get("to"),
                statistic,
              ].join("-")}
              chartType={bucketed ? "bar" : "line"}
              height={preview ? 170 : 195}
              onRange={onRange}
              scopeLabels={scopeLabels}
              observation={observation}
              cursor={cursor}
              onCursor={onCursor}
            />
          </Suspense>
        </ChartBoundary>
      )}
    </section>
  );
}

export function SceneMonitoring({
  onSettings,
  active = false,
  trials = [],
  paused = false,
  ...props
}: LoadViewProps & { onSettings: (values: Record<string, string>) => void }) {
  const { preferences, customized } = useDisplayPreferences();
  const preference = preferences.scene;
  const [cursor, setCursor] = useState<number | null>(null);
  const trialIdentity = props.params.get("trial");
  useEffect(() => setCursor(null), [props.id, trialIdentity]);
  const loadView = useSceneLoadView({
    id: props.id,
    params: props.params,
    scopeLabels: props.scopeLabels,
    active: observationIsActive(active, trials, props.params),
    cursor,
    onCursor: setCursor,
    onRange: props.onRange,
    trials,
    paused,
  });
  const defaults = customized
    ? preference.metrics
    : [
        "ttft",
        "workload_completion",
        "actual_in_flight_concurrency",
        "tpot",
        "itl",
        "e2e",
      ];
  const saved = props.params.get("scene_metrics")?.split(",");
  const validMetrics = new Set(
    chartGroups.flatMap((group) => [...group.metrics]),
  );
  const metrics = defaults.map((value, index) =>
    saved?.[index] && validMetrics.has(saved[index] as never)
      ? saved[index]
      : value,
  );
  const statistics =
    props.params.get("scene_statistics") || preference.statistics.join(",");
  const setMetrics = (next: string[]) =>
    onSettings({ scene_metrics: next.join(",") });
  const setStatistics = (next: string) =>
    onSettings({ scene_statistics: next });
  const more = props.params.get("scene_more") === "true";
  const metricPanel = (metric: string, index: number) => (
    <MetricPanel
      key={index}
      {...props}
      metric={metric}
      statistics={statistics}
      index={index}
      observation={
        loadView.observation && cursor !== null
          ? { ...loadView.observation, at: cursor }
          : loadView.observation
      }
      cursor={cursor}
      onCursor={setCursor}
      onMetric={(next) =>
        setMetrics(
          metrics.map((value, item) => (item === index ? next : value)),
        )
      }
    />
  );
  return (
    <section
      className="scene-monitoring"
      aria-label="测试过程监控"
      ref={loadView.ref}
    >
      <div className="scene-monitor-toolbar">
        <label>
          分布曲线
          <StatisticsSelect
            label="监控分布曲线"
            value={statistics}
            onChange={setStatistics}
            hmAllowed
          />
        </label>
        <span>10 秒桶 · 框选联动时段</span>
        <button
          onClick={() =>
            onSettings({
              scene_metrics: defaults.join(","),
              scene_statistics: "am,p99",
              scene_more: "",
            })
          }
        >
          恢复默认指标
        </button>
      </div>
      {customized ? (
        <>
          <ChartPages preference={preference} label="现场图表布局">
            {preference.charts.includes("load") && loadView.panel}
            {preference.charts.includes("metrics") && metrics.map(metricPanel)}
          </ChartPages>
          {preference.charts.includes("details") && (
            <LoadDetails
              key={`${props.id}-${trialIdentity ?? ""}`}
              id={props.id}
              trials={trials}
              params={props.params}
              paused={paused}
              observation={loadView.observation}
            />
          )}
        </>
      ) : (
        <>
          <div className="scene-analysis-grid">
            {loadView.panel}
            {metrics.slice(0, 2).map(metricPanel)}
            <section className="scene-analysis-help">
              <h3>异常与请求</h3>
              <p>按当前轮次查看失败请求、慢请求和资源采集状态。</p>
              <a
                href={`#/runs/${encodeURIComponent(props.id)}/requests?${props.params}&status=failed`}
              >
                查看失败请求
              </a>
              <a
                href={`#/runs/${encodeURIComponent(props.id)}/diagnostics?${props.params}`}
              >
                资源诊断
              </a>
            </section>
          </div>
          <LoadDetails
            key={`${props.id}-${props.params.get("trial") ?? ""}`}
            id={props.id}
            trials={trials}
            params={props.params}
            paused={paused}
            observation={loadView.observation}
          />

          <details
            className="scene-load-details"
            open={more}
            onToggle={(event) => {
              if (event.currentTarget.open !== more)
                onSettings({
                  scene_more: event.currentTarget.open ? "true" : "",
                });
            }}
          >
            <summary>更多现场指标</summary>
            {more && (
              <div className="scene-monitor-grid">
                {metrics
                  .slice(2)
                  .map((metric, index) => metricPanel(metric, index + 2))}
              </div>
            )}
          </details>
        </>
      )}
    </section>
  );
}

export function RunLoadView({
  active = false,
  trials = [],
  paused = false,
  ...props
}: LoadViewProps) {
  const loadView = useSceneLoadView({
    id: props.id,
    params: props.params,
    scopeLabels: props.scopeLabels,
    active: observationIsActive(active, trials, props.params),
    trials,
    paused,
  });
  return (
    <section
      className="scene-monitoring"
      aria-label="负载过程"
      ref={loadView.ref}
    >
      {loadView.panel}
      <LoadDetails
        key={`${props.id}-${props.params.get("trial") ?? ""}`}
        id={props.id}
        trials={trials}
        params={props.params}
        paused={paused}
        observation={loadView.observation}
      />
    </section>
  );
}

export function SceneMetricPreview(props: SeriesProps) {
  const [metric, setMetric] = useState("input_tokens");
  const [statistics, setStatistics] = useState("am,p99");
  return (
    <MetricPanel
      {...props}
      metric={metric}
      onMetric={setMetric}
      statistics={statistics}
      onStatistics={setStatistics}
      preview
    />
  );
}
