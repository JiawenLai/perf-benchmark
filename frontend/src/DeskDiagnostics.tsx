import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { numeric, path, useRead, type Row, type Settings } from "./api";
import { ErrorMessage } from "./components";
import { reasonLabel, stateLabel } from "./labels";
import { displayUnit, displayValue } from "./result-dashboard-model";
import "./desk-diagnostics.css";

type Props = {
  id: string;
  params: URLSearchParams;
  settings?: Settings;
  activity?: ReactNode;
};
type MonitorPoint = {
  evaluated_at_ms: number;
  value: number | null;
  sample_at_ms: number | null;
  availability: "available" | "unavailable";
  reason: string | null;
  state: "fresh" | "stale" | "unknown";
};
type MonitorSeries = {
  series_id: string;
  metric: string;
  name: string;
  unit: string;
  labels: Record<string, string>;
  identity: Record<string, string>;
  points: MonitorPoint[];
  value: number | null;
  state: "fresh" | "stale" | "unknown";
  reason: string | null;
  sample_time_basis: "collector_sample" | "prometheus_sample";
  max_age_ms: number;
  last_observation: {
    value: number;
    sample_at_ms: number;
    evaluated_at_ms: number;
  } | null;
};
export type MonitorDocument = {
  from_ms: number;
  to_ms: number;
  step_ms: number;
  evaluation_count: number;
  items: {
    group: string;
    name: string;
    state: string;
    series: MonitorSeries[];
    truncated?: boolean;
  }[];
};
const states: Record<string, string> = {
  available: "已取得可用查询点",
  fresh: "最新查询点可用",
  stale: "样本已过期",
  unknown: "没有可用的最新查询点",
  not_configured: "未配置采集",
  expired: "超出七天诊断保留期",
  no_samples: "所选时段无样本",
  backend_unreachable: "监控后端不可达",
  invalid_response: "监控响应无效",
};
const reasons: Record<string, string> = {
  missing: "没有来源样本",
  missing_sample: "没有来源样本",
  invalid_value: "来源数值无效",
  missing_timestamp: "缺少来源时间",
  unmatched_sample: "数值与来源时间无法匹配",
  clock_inconsistent: "来源时间晚于查询时间",
  invalid_identity: "设备来源不完整或冲突",
  duplicate_series: "同一设备有重复序列",
  unsupported_scope: "暂不支持 GPU 实例级样本",
  collector_unavailable: "本轮采集不可用",
  stale: "样本已过期",
};
const display = (value: unknown, unit: unknown = "") => {
  const n = numeric(value);
  if (n === null) return "—";
  if (unit === "bytes")
    return `${(n / 1024 / 1024).toLocaleString("zh-CN", { maximumFractionDigits: 1 })} MiB`;
  const metric = { value: n, unit, availability: "available" };
  return `${displayValue(metric)!.toLocaleString("zh-CN", { maximumSignificantDigits: 4 })}${unit ? ` ${displayUnit(metric)}` : ""}`;
};

function metricText(row: Row, name: string) {
  const metrics = Array.isArray(row.metrics) ? (row.metrics as Row[]) : [];
  const metric = metrics.find(
    (m) =>
      m.metric === name && m.statistic === (name === "itl" ? "am" : "value"),
  );
  const available =
    metric?.availability === "available" && numeric(metric.value) !== null;
  return available
    ? display(metric.value, metric.unit)
    : `不可用（${reasonLabel(metric?.reason ?? "not_recorded")}）`;
}

const freshPoint = (point: MonitorPoint) =>
  point.availability === "available" &&
  point.state === "fresh" &&
  numeric(point.value) !== null &&
  numeric(point.sample_at_ms) !== null &&
  numeric(point.evaluated_at_ms) !== null;
const sampleTime = (value: number) =>
  new Date(value).toLocaleString("zh-CN", { hour12: false });
function sourceLabel(row: MonitorSeries) {
  return (
    [
      row.labels.instance,
      row.labels.gpu != null ? `GPU ${row.labels.gpu}` : null,
      row.labels.process,
      row.labels.model_name,
      row.labels.engine,
    ]
      .filter(Boolean)
      .join(" · ") || "Run 关联资源"
  );
}

function Sparkline({
  row,
  from,
  to,
  step,
  evaluationCount,
}: {
  row: MonitorSeries;
  from: number;
  to: number;
  step: number;
  evaluationCount: number;
}) {
  const segments: MonitorPoint[][] = [];
  let segment: MonitorPoint[] | undefined;
  for (const point of row.points) {
    if (
      !freshPoint(point) ||
      point.evaluated_at_ms < from ||
      point.evaluated_at_ms > to
    ) {
      segment = undefined;
      continue;
    }
    if (
      !segment ||
      point.evaluated_at_ms - segment.at(-1)!.evaluated_at_ms !== step
    ) {
      segment = [];
      segments.push(segment);
    }
    segment.push(point);
  }
  const points = segments.flat();
  if (!points.length || !Number.isFinite(from) || !Number.isFinite(to))
    return null;
  const values = points.map((p) => p.value!);
  const low = Math.min(...values),
    high = Math.max(...values);
  const x = (point: MonitorPoint) =>
    to === from ? 60 : 3 + ((point.evaluated_at_ms - from) / (to - from)) * 114;
  const y = (point: MonitorPoint) =>
    high === low ? 17 : 30 - ((point.value! - low) / (high - low)) * 26;
  const description = `${row.name} · ${sourceLabel(row)}趋势，可用查询点 ${points.length}/${evaluationCount}；每条独立纵轴`;
  return (
    <svg
      viewBox="0 0 120 34"
      className="desk-spark"
      role="img"
      aria-label={description}
    >
      <title>{description}；空白表示没有可用查询点，不代表零。</title>
      {segments.map((part) => {
        const last = part.at(-1)!;
        const coords = part
          .flatMap((point, i) =>
            i === 0
              ? [`${x(point)},${y(point)}`]
              : [`${x(point)},${y(part[i - 1])}`, `${x(point)},${y(point)}`],
          )
          .join(" ");
        return (
          <g key={part[0].evaluated_at_ms}>
            {part.length > 1 && <polyline points={coords} />}
            <circle cx={x(last)} cy={y(last)} r="2.2" />
          </g>
        );
      })}
    </svg>
  );
}

export default function DeskDiagnostics({ id, params, activity }: Props) {
  const host = useRef<HTMLElement>(null);
  const [visible, setVisible] = useState(
    typeof IntersectionObserver === "undefined",
  );
  useEffect(() => {
    if (typeof IntersectionObserver === "undefined" || !host.current) return;
    const observer = new IntersectionObserver(
      ([entry]) => setVisible(entry.isIntersecting),
      { rootMargin: "160px" },
    );
    observer.observe(host.current);
    return () => observer.disconnect();
  }, []);
  const scope = {
    trial: params.get("trial") || undefined,
    from: params.get("from") || undefined,
    to: params.get("to") || undefined,
  };
  const topPath = path(id, "request-top", scope);
  // A global Top requires a full read-time ranking pass. Keep this observer
  // disabled so Run polling cannot rescan a large active result every 5 seconds.
  const top = useRead(topPath, false);
  const attempted = useRef<string | null>(null);
  useEffect(() => {
    if (!visible || attempted.current === topPath) return;
    attempted.current = topPath;
    if (top.dataUpdatedAt === 0 && !top.error) void top.refetch();
  }, [visible, topPath, top.dataUpdatedAt, top.error, top.refetch]);
  const monitor = useRead(path(id, "monitor", scope), visible);
  const monitorData = monitor.data as MonitorDocument | undefined;
  const monitorGroups = [
    { key: "service", name: "推理服务" },
    { key: "gpu", name: "GPU" },
    { key: "client", name: "工具自身" },
  ];
  const allUnconfigured =
    !monitor.error &&
    monitorGroups.every(({ key }) => {
      const group = monitorData?.items?.find((item) => item.group === key);
      return (
        group?.state === "not_configured" &&
        Array.isArray(group.series) &&
        group.series.length === 0
      );
    });
  const base = `/runs/${encodeURIComponent(id)}`;
  const link = (section: string) => {
    const next = new URLSearchParams(params);
    next.set("section", section);
    return `${base}/diagnostics?${next}`;
  };
  const requestLink = (turnId: unknown) => {
    const next = new URLSearchParams(params);
    next.set("selected_turn", String(turnId));
    next.delete("offset");
    next.delete("attempt_offset");
    return `${base}/requests?${next}`;
  };
  return (
    <section
      className="desk-diagnostics"
      ref={host}
      aria-label="请求与资源诊断摘要"
    >
      <div className="desk-upper-row">
        <div className="desk-activity-panel">
          {activity ?? <p className="desk-empty">辅助图尚未提供</p>}
        </div>
        <article className="desk-top-panel">
          <header className="desk-panel-heading">
            <h2>
              请求 Top 5 <small>E2E ↓</small>
            </h2>
            <Link to={`${base}/requests?${params}`}>完整请求 ↗</Link>
          </header>
          <div
            className="desk-snapshot-toolbar"
            title="当前 Trial 与时间范围内，按已保存最终 Turn E2E 排名；快照仅手动刷新。"
          >
            <span>
              {top.isFetching
                ? "正在查询…"
                : top.dataUpdatedAt > 0
                  ? `查询时间 ${new Date(top.dataUpdatedAt).toLocaleTimeString("zh-CN")}`
                  : "尚未取得快照"}
            </span>
            <button
              disabled={top.isFetching || !visible}
              onClick={() => void top.refetch()}
            >
              刷新 Top
            </button>
          </div>
          <div className="desk-top-body">
            <ErrorMessage error={top.error} />
            {!top.error && top.isPending && (
              <p className="desk-empty" role="status">
                {visible ? "正在读取慢请求…" : "进入视野后读取请求摘要"}
              </p>
            )}
            {!top.error && top.data && !top.data.items?.length && (
              <p className="desk-empty">所选范围无 E2E 可用的已提交请求。</p>
            )}
            {!top.error && !!top.data?.items?.length && (
              <ol className="desk-top-list" aria-label="所选范围 E2E 最慢请求">
                {top.data.items.map((row, i) => {
                  const fullName = String(row.request ?? row.turn_id);
                  const evidence = `${fullName}\nTTFT: ${metricText(row, "ttft")} · TPOT: ${metricText(row, "tpot")} · ITL 均值: ${metricText(row, "itl")}\n输入/输出: ${display(row.input_tokens)} / ${display(row.output_tokens)} · 缓存 token: ${display(row.cached_tokens)}`;
                  return (
                    <li key={String(row.turn_id)}>
                      <Link
                        className="desk-top-row"
                        to={requestLink(row.turn_id)}
                        title={evidence}
                        aria-label={`${fullName}，E2E ${metricText(row, "e2e")}，${stateLabel(row.status)}，${row.trace_id ? "有 Trace 身份" : "未创建 Trace"}`}
                      >
                        <span className="desk-rank">{i + 1}</span>
                        <span className="desk-request-short">{fullName}</span>
                        <strong>{metricText(row, "e2e")}</strong>
                        <span
                          className={`desk-state-dot desk-state-${String(row.status)}`}
                          title={stateLabel(row.status)}
                          aria-label={stateLabel(row.status)}
                        />
                        <span
                          className={`desk-trace-dot ${row.trace_id ? "has-trace" : "no-trace"}`}
                          title={
                            row.trace_id
                              ? "有 Trace 身份，不代表已导出"
                              : "未创建 Trace"
                          }
                          aria-label={
                            row.trace_id ? "有 Trace 身份" : "未创建 Trace"
                          }
                        />
                      </Link>
                    </li>
                  );
                })}
              </ol>
            )}
          </div>
          <footer className="desk-panel-footer">
            <span>所选范围 · 终态快照</span>
            <Link to={`${base}/trace?${params}`}>完整 Trace ↗</Link>
          </footer>
        </article>
      </div>
      <div
        className={`desk-monitor-grid${allUnconfigured ? " is-unconfigured" : ""}`}
        role={allUnconfigured ? "group" : undefined}
        aria-label={allUnconfigured ? "监控采集未配置" : undefined}
      >
        {monitorGroups.map(({ key, name }, index) => {
          const group = monitor.error
            ? undefined
            : monitorData?.items?.find((item) => item.group === key);
          const series = group?.series ?? [];
          const preview = series.slice(0, key === "client" ? 4 : 2);
          const empty = monitor.error
            ? "资源查询失败"
            : monitor.isPending
              ? visible
                ? "正在读取资源样本…"
                : "进入视野后读取监控"
              : (states[String(group?.state)] ?? "采集状态未提供");
          const limited =
            group?.truncated === true || preview.length < series.length;
          return (
            <section
              className={`desk-resource-panel desk-resource-${key} ${preview.length ? "has-series" : "is-empty"}`}
              key={key}
              aria-label={`${name}监控`}
            >
              <header className="desk-panel-heading">
                <h2>{name}</h2>
                <Link to={link(key)}>展开 ↗</Link>
              </header>
              <div className="desk-resource-body">
                {monitor.error && index === 0 ? (
                  <>
                    <ErrorMessage error={monitor.error} />
                    {monitor.dataUpdatedAt > 0 && (
                      <p className="desk-resource-query-time">
                        最后成功查询：{sampleTime(monitor.dataUpdatedAt)}
                      </p>
                    )}
                  </>
                ) : !preview.length ? (
                  <p className="desk-resource-empty">{empty}</p>
                ) : (
                  preview.map((row) => {
                    const latest = row.points.at(-1);
                    const fresh =
                      row.state === "fresh" &&
                      numeric(row.value) !== null &&
                      latest != null &&
                      freshPoint(latest);
                    const source = sourceLabel(row);
                    const identity = Object.entries(row.identity)
                      .map(([name, value]) => `${name}=${value}`)
                      .join(" · ");
                    const basis =
                      row.sample_time_basis === "collector_sample"
                        ? "采集时间"
                        : "Prometheus 样本时间";
                    const status = fresh
                      ? states.fresh
                      : row.reason
                        ? (reasons[row.reason] ?? reasonLabel(row.reason))
                        : states[row.state];
                    const observation = row.last_observation;
                    const available = row.points.filter(freshPoint).length;
                    const coverage = `可用查询点 ${available}/${monitorData!.evaluation_count}`;
                    const timing = `${basis}；时效门槛 ${row.max_age_ms / 1000} 秒；${coverage}，不是原始采样覆盖率`;
                    return (
                      <div
                        className={`desk-resource-row ${fresh ? "" : "desk-resource-unavailable"}`}
                        key={row.series_id}
                        title={`${row.name} · ${identity}\n${status} · ${timing}`}
                      >
                        <span className="desk-resource-name">
                          <span>{row.name}</span>
                          <small>{source}</small>
                        </span>
                        <strong
                          aria-label={`${row.name} · ${source}，${status}`}
                        >
                          {fresh ? display(row.value, row.unit) : "—"}
                        </strong>
                        <Sparkline
                          row={row}
                          from={monitorData!.from_ms}
                          to={monitorData!.to_ms}
                          step={monitorData!.step_ms}
                          evaluationCount={monitorData!.evaluation_count}
                        />
                        <span className="desk-resource-status" title={timing}>
                          {fresh
                            ? `${coverage} · ${basis} ${sampleTime(latest!.sample_at_ms!)}`
                            : `${status}${observation ? `；上次观测 ${display(observation.value, row.unit)}，${basis} ${sampleTime(observation.sample_at_ms)}` : ""}`}
                        </span>
                      </div>
                    );
                  })
                )}
              </div>
              {!allUnconfigured && (
                <footer className="desk-panel-footer">
                  <span title="末五分钟内的查询点；Run 资源可能共享，不能归为选中 Trial 独占；每条趋势独立纵轴。">
                    截至所选结束时刻 · {limited ? "部分系列" : "关联资源"}
                  </span>
                  <span aria-hidden="true">
                    {key === "client"
                      ? "CLIENT"
                      : key === "gpu"
                        ? "GPU"
                        : "SERVICE"}
                  </span>
                </footer>
              )}
            </section>
          );
        })}
      </div>
    </section>
  );
}
