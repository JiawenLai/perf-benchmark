import { useState } from "react";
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
import TaskStatus from "../TaskStatus";
import { ErrorMessage } from "../components";
import DiagnosticFrame, { DiagnosticScopeNote } from "../DiagnosticFrame";
import RunSwitcher from "../RunSwitcher";
import { QualitySummaryView } from "../ResponseQuality";
import TaskNavigation from "../TaskNavigation";
import ResourceMonitor from "../ResourceMonitor";
import TimeRangeForm from "../TimeRangeForm";
import { trialLabel } from "../labels";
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

function AdvancedDiagnostics({
  url,
  sessionId,
}: {
  url?: string;
  sessionId?: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <details
      className="desk-advanced-diagnostics"
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>高级诊断：完整 Grafana 看板</summary>
      {open && (
        <>
          <DiagnosticScopeNote sessionId={sessionId} />
          <DiagnosticFrame
            url={url}
            title="运行监控"
            unavailable="未配置 Grafana 地址。已保存的结果与请求证据仍可在工作台查看。"
          />
        </>
      )}
    </details>
  );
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
  const nativeGroup =
    !query.source &&
    (section === "service" || section === "gpu" || section === "client")
      ? section
      : undefined;
  const canRefresh = kind === "trace" || !!nativeGroup;
  const refresh = useRefresh(!row || !terminal(row.status), id, canRefresh);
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
  const grafanaUnavailable =
    settings?.grafana_available === false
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
  const fullDashboardUrl = expired
    ? undefined
    : grafanaLink(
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
            <h1>{kind === "trace" ? "请求与 Trace" : "监控与排查"}</h1>
            <TaskStatus value={row?.status} reason={row?.failure_reason} />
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
          {canRefresh && <button onClick={() => void refresh()}>刷新</button>}
        </div>
      </header>
      <TaskNavigation
        active={kind}
        hrefs={{
          scene: `/runs/${encodeURIComponent(id)}?${sceneScope}`,
          results: `/runs/${encodeURIComponent(id)}/results?${back}`,
          requests: `/runs/${encodeURIComponent(id)}/requests?${back}`,
          trace: `/runs/${encodeURIComponent(id)}/trace?${back}`,
          diagnostics: `/runs/${encodeURIComponent(id)}/diagnostics?${back}`,
        }}
      />
      <ErrorMessage error={run.error} />
      {kind === "diagnostics" && row && (
        <QualitySummaryView
          id={id}
          trial={query.trial}
          enabled={row.response_quality_enabled === true}
        />
      )}
      <ErrorMessage error={trials.error} />
      <section className="desk-diagnostic-scope" aria-label="当前排查范围">
        <p>
          <strong>{row ? text(row.name) : id}</strong>
          {" · "}
          {query.trial
            ? text(selectedTrial?.name ?? query.trial)
            : "全部测试轮次"}
          {" · "}
          {scopeFrom} → {scopeTo === "now" ? "当前时间" : scopeTo}
        </p>
        <small className="identity">
          Run：{id}
          {query.trial ? ` · Trial：${query.trial}` : " · Trial：全部"} ·
          {diagnosticRange
            ? "时段跟随当前诊断入口；数字为毫秒时间戳"
            : "时间为毫秒时间戳"}
        </small>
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
          grafanaAvailable={!!settings?.grafana_url}
          tempoAvailable={settings?.tempo_available !== false}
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
                  <p className="muted">
                    核心趋势与采集状态。空白表示没有可用查询点，不代表零；每条趋势使用独立纵轴。
                  </p>
                </div>
                {fullDashboardUrl && (
                  <a href={fullDashboardUrl} target="_blank" rel="noreferrer">
                    打开完整 Grafana 看板 ↗
                  </a>
                )}
              </section>
              <ResourceMonitor key={id + nativeGroup} id={id} params={params} group={nativeGroup} />
              {expired ? (
                <p className="muted">
                  已超出七天诊断保留期，正式汇总仍可查看。
                </p>
              ) : settings?.grafana_available === false ? (
                <p className="muted">{grafanaUnavailable}</p>
              ) : settings ? (
                <AdvancedDiagnostics
                  key={nativeGroup}
                  url={diagnosticUrl}
                  sessionId={query.session_id || undefined}
                />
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
                  <p className="muted">
                    {query.source
                      ? "下方保留从请求或趋势进入的诊断入口。可打开完整看板继续查看其他诊断。"
                      : "下方单独展开所选诊断面板，数据可用性以采集状态为准。"}
                  </p>
                </div>
                {fullDashboardUrl && (
                  <a href={fullDashboardUrl} target="_blank" rel="noreferrer">
                    打开完整 Grafana 看板 ↗
                  </a>
                )}
              </section>
              <DiagnosticScopeNote sessionId={query.session_id || undefined} />
              <DiagnosticFrame
                url={diagnosticUrl}
                title="运行监控"
                unavailable={
                  expired
                    ? "已超出七天诊断保留期，正式汇总仍可查看。"
                    : tempoUnavailable && settings?.grafana_url
                      ? "Tempo 当前不可用。已保存的请求证据仍可在工作台查看。"
                      : grafanaUnavailable
                }
              />
            </>
          )}
        </section>
      )}
    </div>
  );
}
