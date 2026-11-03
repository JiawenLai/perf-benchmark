import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { numeric, path, useRead, type Row, type Settings } from "./api";
import { ErrorMessage } from "./components";
import { reasonLabel, stateLabel } from "./labels";
import ResourceMonitor, {
  displayResourceValue as display,
} from "./ResourceMonitor";
import "./desk-diagnostics.css";

type Props = {
  id: string;
  params: URLSearchParams;
  settings?: Settings;
  activity?: ReactNode;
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
  const base = `/runs/${encodeURIComponent(id)}`;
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
        {activity && <div className="desk-activity-panel">{activity}</div>}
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
      <ResourceMonitor id={id} params={params} enabled={visible} compact />
    </section>
  );
}
