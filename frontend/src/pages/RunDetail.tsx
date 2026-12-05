import {
  Link,
  useLocation,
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
import TaskStatus from "../TaskStatus";
import TaskInfo, { TaskRefresh } from "../TaskInfo";
import { ErrorMessage } from "../components";
import InspectionResults from "../InspectionResults";
import { QualitySummaryView } from "../ResponseQuality";
import TaskNavigation from "../TaskNavigation";
import { taskHref } from "../task-routes";
import ResourceMonitor from "../ResourceMonitor";
import TimeRangeForm from "../TimeRangeForm";
import { timeBound, trialLabel } from "../labels";
import TracePane from "../TracePane";
import "../run-desk.css";
import "../task-detail.css";

const SECTIONS = [
  ["service", "推理服务"],
  ["gpu", "GPU / NPU"],
  ["client", "工具自身"],
  ["logs", "日志"],
  ["profiling", "CPU 分析"],
] as const;
const PANELS: Record<string, number> = { logs: 95, profiling: 96 };

function defaultResourceSection(kinds: unknown) {
  if (Array.isArray(kinds)) {
    if (kinds.includes("engines")) return "service";
    if (kinds.includes("gpu") || kinds.includes("shared_gpu")) return "gpu";
  }
  return "client";
}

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
  const location = useLocation();
  const run = useRead(`/api/runs/${encodeURIComponent(id)}`);
  const row = run.data?.items?.[0];
  const resultsReady = !!row && row.results_ready !== false;
  const trials = useRead(path(id, "trials"), resultsReady);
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
    setParams(next, { state: location.state });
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
    setParams(next, { state: location.state });
  };
  const section =
    SECTIONS.find(([key]) => key === query.section)?.[0] ??
    defaultResourceSection(row?.monitoring_target_kinds);
  const nativeGroup =
    !query.source &&
    (section === "service" || section === "gpu" || section === "client")
      ? section
      : undefined;
  const canRefresh = kind === "trace" || !!nativeGroup;
  const refresh = useRefresh(!row || !terminal(row.status), id, canRefresh);
  const refreshAction = canRefresh && (
    <TaskRefresh onRefresh={() => void refresh()} />
  );
  let relative = query.source || row?.run_url;
  if (!query.source && typeof relative === "string" && PANELS[section]) {
    const selected = new URL(relative, "http://workbench.invalid");
    selected.searchParams.set("viewPanel", String(PANELS[section]));
    relative = selected.pathname + selected.search;
  }
  const expired = row?.trend_status === "超出 7 天诊断保留期";
  const tempoUnavailable =
    query.source?.startsWith("/explore?") &&
    settings?.tempo_available === false;
  const grafanaUnavailable = settings?.grafana_url
    ? "Grafana 当前不可用。已保存的结果与请求证据仍可在工作台查看。"
    : "未配置 Grafana 地址。已保存的结果与请求证据仍可在工作台查看。";
  const diagnosticUrl =
    expired || tempoUnavailable
      ? undefined
      : grafanaLink(
          settings?.grafana_url,
          relative,
          Intl.DateTimeFormat().resolvedOptions().timeZone,
          params,
          id,
        );
  const fullDashboardUrl = grafanaLink(
    settings?.grafana_url,
    row?.run_url,
    Intl.DateTimeFormat().resolvedOptions().timeZone,
    params,
    id,
  );
  const selectedTrial = trials.data?.items?.find(
    (trial) => trial.trial_id === query.trial,
  );
  let diagnosticRange:
    { from?: string | number; to?: string | number } | undefined;
  if (kind === "diagnostics" && !nativeGroup && diagnosticUrl) {
    const effectiveUrl = new URL(diagnosticUrl, window.location.href);
    // grafanaLink has validated Explore panes and applied explicit time overrides.
    diagnosticRange = effectiveUrl.pathname.endsWith("/explore")
      ? (JSON.parse(effectiveUrl.searchParams.get("panes")!).workbench.range ??
        {})
      : {
          from: effectiveUrl.searchParams.get("from") ?? undefined,
          to: effectiveUrl.searchParams.get("to") ?? undefined,
        };
  }
  const scopeFrom = diagnosticRange
    ? (diagnosticRange.from ?? "看板默认开始")
    : query.from || (numeric(row?.start_ms) ?? "测试开始（时间未记录）");
  const scopeTo = diagnosticRange
    ? (diagnosticRange.to ?? "看板默认结束")
    : query.to ||
      (numeric(row?.end_ms) ??
        (row && !terminal(row.status) ? "now" : "测试结束（时间未记录）"));
  return (
    <div className="run-desk desk-detail-page">
      <header className="desk-header">
        <div className="desk-identity">
          <div className="desk-title">
            <h2 title={row ? text(row.name) : id}>
              {row ? text(row.name) : id}
            </h2>
            <TaskStatus value={row?.status} reason={row?.failure_reason} />
          </div>
        </div>
        <div className="desk-header-actions">
          <TaskInfo id={id} task={row} />
        </div>
      </header>
      <TaskNavigation
        id={id}
        active={kind}
        params={params}
        requestActions={kind === "trace" ? refreshAction : undefined}
      >
        {kind === "diagnostics" && (
          <div className="task-view-toolbar">
            <nav className="task-section-tabs" aria-label="诊断分类">
              {SECTIONS.map(([key, label]) => {
                return (
                  <Link
                    key={key}
                    className="task-section-tab"
                    aria-current={
                      !query.source && section === key ? "page" : undefined
                    }
                    state={location.state}
                    to={taskHref(id, "diagnostics", params, {
                      section: key,
                      source: "",
                    })}
                  >
                    {label}
                  </Link>
                );
              })}
            </nav>
            <div className="task-view-actions">
              {refreshAction}
              {fullDashboardUrl && (
                <a
                  className="task-external-action"
                  href={fullDashboardUrl}
                  target="_blank"
                  rel="noreferrer"
                >
                  打开完整 Grafana 看板 ↗
                </a>
              )}
            </div>
          </div>
        )}
        {kind === "trace" && (
          <h2 className="task-content-heading">请求与 Trace</h2>
        )}
        <ErrorMessage error={run.error} />
        <ErrorMessage error={trials.error} />
        <section className="desk-diagnostic-scope" aria-label="当前排查范围">
          <p>
            <strong title={`Run：${id} · Trial：${query.trial || "全部"}`}>
              {selectedTrial
                ? trialLabel(selectedTrial)
                : query.trial || "全部测试轮次"}
            </strong>
            <span>
              {diagnosticRange && "看板时段 · "}
              {timeBound(scopeFrom)} → {timeBound(scopeTo)} · UTC
            </span>
          </p>
        </section>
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
            <p className="muted identity">
              Run：{id} · Trial：{query.trial || "全部"}
            </p>
            <label>
              测试轮次
              <select
                value={query.trial || ""}
                onChange={(e) => update("trial", e.target.value)}
              >
                <option value="">全部测试轮次</option>
                {trials.data?.items?.map((trial) => (
                  <option
                    key={text(trial.trial_id)}
                    value={text(trial.trial_id)}
                  >
                    {trialLabel(trial)}
                  </option>
                ))}
              </select>
            </label>
          </TimeRangeForm>
        </details>
        {!resultsReady ? (
          row?.results_ready === false && (
            <p role="status">
              {terminal(row.status)
                ? "任务已结束，尚无正式结果。"
                : "等待任务写入正式结果…"}
            </p>
          )
        ) : kind === "trace" ? (
          <TracePane
            id={id}
            params={params}
            onRequest={(turn) => update("selected_turn", turn)}
            onStatus={(status) => update("status", status)}
            grafanaUrl={settings?.grafana_url}
            tempoAvailable={settings?.tempo_available !== false}
            onDiagnostic={() => {
              navigate(
                taskHref(id, "diagnostics", params, {
                  section: "",
                  source: "",
                }),
                { state: { taskReturn: location.pathname + location.search } },
              );
            }}
          />
        ) : (
          <section className="desk-full-diagnostics">
            {nativeGroup ? (
              <>
                <section
                  className="desk-diagnostic-direction"
                  aria-label="资源监控说明"
                >
                  <div>
                    <h2>
                      {SECTIONS.find(([key]) => key === section)?.[1]}资源趋势
                    </h2>
                  </div>
                </section>
                <ResourceMonitor
                  key={id + nativeGroup}
                  id={id}
                  params={params}
                  group={nativeGroup}
                />
                {expired ? (
                  <p className="muted">
                    已超出七天诊断保留期，正式汇总仍可查看。
                  </p>
                ) : settings &&
                  (!settings.grafana_url ||
                    settings.grafana_available === false) ? (
                  <p role="status" className="muted">
                    {grafanaUnavailable}
                  </p>
                ) : null}
              </>
            ) : (
              <>
                <section
                  className="desk-diagnostic-direction"
                  aria-label="排查方向说明"
                >
                  <div>
                    <h2>
                      {query.source
                        ? "所选诊断入口"
                        : `${SECTIONS.find(([key]) => key === section)?.[1]}诊断`}
                    </h2>
                  </div>
                </section>
                <div className="diagnostic-handoff">
                  {diagnosticUrl && (
                    <a
                      className="task-external-action"
                      href={diagnosticUrl}
                      target="_blank"
                      rel="noreferrer"
                    >
                      在 Grafana 中查看 ↗
                    </a>
                  )}
                  {!query.source &&
                    section === "logs" &&
                    row?.managed_task === true &&
                    row.log_available === true && (
                      <a
                        className="task-external-action"
                        href={`api/runs/${encodeURIComponent(id)}/task.log`}
                        download
                      >
                        下载任务日志
                      </a>
                    )}
                  {!query.source &&
                    section === "profiling" &&
                    diagnosticUrl && (
                      <p className="muted">
                        CPU 分析使用 Pyroscope 采集的样本。
                      </p>
                    )}
                  {(!diagnosticUrl ||
                    expired ||
                    settings?.grafana_available === false) && (
                    <p role="status" className="muted">
                      {expired
                        ? "已超出七天诊断保留期，正式汇总仍可查看。"
                        : tempoUnavailable && settings?.grafana_url
                          ? "Tempo 当前不可用。已保存的请求证据仍可在工作台查看。"
                          : !diagnosticUrl &&
                              settings?.grafana_url &&
                              settings.grafana_available !== false
                            ? "当前诊断入口没有可用的面板地址。"
                            : grafanaUnavailable}
                    </p>
                  )}
                </div>
              </>
            )}
          </section>
        )}
        {kind === "diagnostics" && row?.response_inspector_enabled === true && (
          <section aria-label="Response Inspector">
            <h2>回复检查与判定</h2>
            <InspectionResults
              key={id + String(query.trial)}
              id={id}
              trial={query.trial}
            />
          </section>
        )}
        {kind === "diagnostics" && row?.response_quality_enabled === true && (
          <QualitySummaryView id={id} trial={query.trial} enabled />
        )}
      </TaskNavigation>
    </div>
  );
}
