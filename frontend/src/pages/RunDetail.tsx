import {
  Link,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import {
  grafanaLink,
  numeric,
  path,
  terminal,
  text,
  useRead,
  useRefresh,
  type Settings,
} from "../api";
import { ErrorMessage, State } from "../components";
import DiagnosticFrame, { DiagnosticScopeNote } from "../DiagnosticFrame";
import RunSwitcher from "../RunSwitcher";
import TimeRangeForm from "../TimeRangeForm";
import { trialLabel } from "../labels";
import TracePane from "../TracePane";
import "../run-desk.css";
import "../task-detail.css";

const SECTIONS = [
  ["service", "推理服务"],
  ["gpu", "GPU"],
  ["client", "工具自身"],
  ["logs", "日志"],
  ["profiling", "CPU 分析"],
  ["nsight", "Nsight"],
] as const;
const PANELS: Record<string, number> = { logs: 95, profiling: 96, nsight: 85 };

export default function RunDetail({
  kind,
  settings,
}: {
  kind: "trace" | "diagnostics";
  settings?: Settings;
}) {
  const id = useParams().runId!;
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const run = useRead(`/api/runs/${encodeURIComponent(id)}`);
  const trials = useRead(path(id, "trials"));
  const row = run.data?.items?.[0];
  const refresh = useRefresh(
    !row || !terminal(row.status),
    id,
    kind === "trace",
  );
  const query = Object.fromEntries(params);
  const update = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    if (["trial", "from", "to", "status"].includes(key)) {
      next.delete("selected_turn");
      next.delete("timeline_page");
      next.delete("source");
    }
    setParams(next);
  };
  const applyRange = (from: string, to: string) => {
    const next = new URLSearchParams(params);
    for (const [key, value] of [
      ["from", from],
      ["to", to],
    ]) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    next.delete("selected_turn");
    next.delete("timeline_page");
    next.delete("source");
    setParams(next);
  };
  const back = new URLSearchParams(params);
  back.delete("section");
  back.delete("source");
  back.delete("timeline_page");
  const sceneScope = new URLSearchParams(back);
  sceneScope.set("panel", "scene");
  const section =
    SECTIONS.find(([key]) => key === query.section)?.[0] || "service";
  let relative = query.source || row?.run_url;
  if (!query.source && typeof relative === "string" && PANELS[section]) {
    const selected = new URL(relative, "http://workbench.invalid");
    selected.searchParams.set("viewPanel", String(PANELS[section]));
    relative = selected.pathname + selected.search;
  }
  const expired = row?.trend_status === "超出 7 天诊断保留期";
  const diagnosticUrl = expired
    ? undefined
    : grafanaLink(
        settings?.grafana_url,
        relative,
        Intl.DateTimeFormat().resolvedOptions().timeZone,
        params,
        id,
      );
  return (
    <div className="run-desk desk-detail-page">
      <header className="desk-header">
        <div className="desk-identity">
          <div className="desk-title">
            <h1>{kind === "trace" ? "请求与 Trace" : "监控与排查"}</h1>
            <State value={row?.status} />
          </div>
          <div className="run-breadcrumb">
            <Link to={`/runs/${encodeURIComponent(id)}?${back}`}>
              ← 返回工作台
            </Link>
            <small className="muted">{row ? text(row.name) : id}</small>
          </div>
        </div>
        <div className="desk-header-actions">
          <RunSwitcher id={id} name={row ? text(row.name) : undefined} />
          {kind === "trace" && (
            <button onClick={() => void refresh()}>刷新</button>
          )}
        </div>
      </header>
      <nav className="task-page-nav" aria-label="任务页面">
        {[
          ["", "压测现场", sceneScope],
          ["/results", "测试结果", back],
          ["/requests", "请求明细", back],
          ["/trace", "请求 Trace", back],
          ["/diagnostics", "资源诊断", back],
        ].map(([suffix, label, scope]) => (
          <Link
            key={String(suffix)}
            to={`/runs/${encodeURIComponent(id)}${suffix}?${scope}`}
            aria-current={suffix === `/${kind}` ? "page" : undefined}
          >
            {String(label)}
          </Link>
        ))}
      </nav>
      <ErrorMessage error={run.error} />
      <ErrorMessage error={trials.error} />
      <details className="desk-detail-filter">
        <summary>轮次与精确时段</summary>
        <TimeRangeForm
          key={`${query.from}-${query.to}`}
          from={query.from}
          to={query.to}
          defaultFrom={numeric(row?.start_ms)}
          defaultTo={numeric(row?.end_ms)}
          onApply={applyRange}
          onReset={() => applyRange("", "")}
        >
          <label>
            测试轮次
            <select
              value={query.trial || ""}
              onChange={(e) => update("trial", e.target.value)}
            >
              <option value="">全部测试轮次</option>
              {trials.data?.items?.map((trial) => (
                <option key={text(trial.trial_id)} value={text(trial.trial_id)}>
                  {trialLabel(trial)}
                </option>
              ))}
            </select>
          </label>
        </TimeRangeForm>
      </details>
      {kind === "trace" ? (
        <TracePane
          id={id}
          params={params}
          onRequest={(turn) => update("selected_turn", turn)}
          onStatus={(status) => update("status", status)}
          onDiagnostic={(source) => {
            const next = new URLSearchParams(params);
            if (source) next.set("source", source);
            navigate(`/runs/${encodeURIComponent(id)}/diagnostics?${next}`);
          }}
        />
      ) : (
        <section className="desk-full-diagnostics">
          <nav className="desk-detail-nav" aria-label="诊断分类">
            {SECTIONS.map(([key, label]) => {
              const next = new URLSearchParams(params);
              next.set("section", key);
              next.delete("source");
              return (
                <Link
                  key={key}
                  aria-current={section === key ? "page" : undefined}
                  to={`?${next}`}
                >
                  {label}
                </Link>
              );
            })}
          </nav>
          <p className="muted">
            完整看板保留服务、缓存、投机、GPU、客户端与链路诊断。服务、GPU
            和工具自身位于看板的对应分区；日志和性能分析可单独展开。
          </p>
          <DiagnosticScopeNote sessionId={query.session_id || undefined} />
          <DiagnosticFrame
            url={diagnosticUrl}
            title="运行监控"
            unavailable={
              expired
                ? "已超出七天诊断保留期，正式汇总仍可查看。"
                : "未配置 Grafana 地址。已保存的结果与请求证据仍可在工作台查看。"
            }
          />
        </section>
      )}
    </div>
  );
}
