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
const states: Record<string, string> = {
  available: "已取得样本",
  stale: "样本落后所选结束时间",
  not_configured: "未配置采集",
  expired: "超出七天诊断保留期",
  no_samples: "所选时段无样本",
  backend_unreachable: "监控后端不可达",
  invalid_response: "监控响应无效",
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

function Sparkline({ row }: { row: Row }) {
  const points = (
    Array.isArray(row.points) ? (row.points as Row[]) : []
  ).filter(
    (point) => numeric(point.time) !== null && numeric(point.value) !== null,
  );
  if (!points.length) return null;
  const times = points.map((p) => numeric(p.time)!);
  const values = points.map((p) => numeric(p.value)!);
  const start = Math.min(...times),
    end = Math.max(...times);
  const low = Math.min(...values),
    high = Math.max(...values);
  const x = (i: number) =>
    end === start ? 60 : 3 + ((times[i] - start) / (end - start)) * 114;
  const y = (i: number) =>
    high === low ? 17 : 30 - ((values[i] - low) / (high - low)) * 26;
  const coords = points.map((_, i) => `${x(i)},${y(i)}`).join(" ");
  return (
    <svg
      viewBox="0 0 120 34"
      className="desk-spark"
      role="img"
      aria-label={`${String(row.name)}趋势，共${points.length}个样本；每条独立纵轴`}
    >
      {points.length > 1 && <polyline points={coords} />}
      <circle cx={x(points.length - 1)} cy={y(points.length - 1)} r="2.2" />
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
  const monitorGroups = [
    { key: "service", name: "推理服务" },
    { key: "gpu", name: "GPU" },
    { key: "client", name: "工具自身" },
  ];
  const allUnconfigured =
    !monitor.error &&
    monitorGroups.every(({ key }) => {
      const group = monitor.data?.items?.find((item) => item.group === key);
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
            : monitor.data?.items?.find((item) => item.group === key);
          const series = Array.isArray(group?.series)
            ? (group.series as Row[])
            : [];
          const distinct = series.filter(
            (row, i) =>
              series.findIndex((other) => other.metric === row.metric) === i,
          );
          const preview = distinct.slice(0, key === "client" ? 4 : 2);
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
                  <ErrorMessage error={monitor.error} />
                ) : !preview.length ? (
                  <p className="desk-resource-empty">{empty}</p>
                ) : (
                  preview.map((row, i) => {
                    const labels =
                      row.labels && typeof row.labels === "object"
                        ? Object.values(row.labels).join(" · ")
                        : "Run 关联资源";
                    return (
                      <div
                        className={`desk-resource-row ${row.state === "stale" ? "desk-resource-stale" : ""}`}
                        key={`${String(row.metric)}-${i}`}
                        title={`${String(row.name)} · ${labels} · ${states[String(row.state)] ?? ""}`}
                      >
                        <span>{String(row.name)}</span>
                        <strong>{display(row.value, row.unit)}</strong>
                        <Sparkline row={row} />
                        {row.state === "stale" && (
                          <span className="desk-stale" aria-label="样本落后">
                            ·
                          </span>
                        )}
                      </div>
                    );
                  })
                )}
              </div>
              {!allUnconfigured && (
                <footer className="desk-panel-footer">
                  <span title="Run 资源可能共享，不能归为选中 Trial 独占；每条趋势独立纵轴。">
                    末五分钟 · {limited ? "部分系列" : "关联资源"} · 独立纵轴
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
