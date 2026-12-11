import {
  lazy,
  Suspense,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import { useQuery } from "@tanstack/react-query";
import { taskFailureReason } from "../TaskStatus";
import StopTask from "../StopTask";
import DeleteTask from "../DeleteTask";
import TaskInfo, { TaskRefresh } from "../TaskInfo";
import {
  Link,
  useLocation,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import {
  api,
  numeric,
  path,
  text,
  terminal,
  useRead,
  useRefresh,
  type Settings,
} from "../api";
import {
  ChartBoundary,
  ErrorMessage,
  Json,
  Panel,
  State,
  Table,
  Updated,
} from "../components";
import TimeRangeForm from "../TimeRangeForm";
import { DiagnosticsDisclosure } from "../DeskDiagnostics";
import TaskNavigation from "../TaskNavigation";
import { taskHref } from "../task-routes";
import "../run-desk.css";
import "../workbench-analysis.css";
import RunScene from "../RunScene";
import RunStages from "../RunStages";
import RunDownloads from "../RunDownloads";
import PerformanceOverview, { hasRunOverview } from "../PerformanceOverview";
import ResultSummary from "../ResultSummary";
import PrefixCacheEvidence, {
  CacheWarmupEvidence,
} from "../PrefixCacheEvidence";
import MetricExplorer from "../MetricExplorer";
import ResultMetrics, { RESULT_METRIC_GROUPS } from "../ResultMetrics";
import "../results.css";
import "../task-detail.css";
import { taskLabel, timeBound, windowLabel, trialLabel } from "../labels";
const ResultDashboard = lazy(() => import("../ResultDashboard"));

function TaskFailureLog({ id }: { id: string }) {
  const href = `api/runs/${encodeURIComponent(id)}/task.log`;
  const url = `${href}?preview=tail`;
  const log = useQuery({
    queryKey: ["api", url],
    queryFn: ({ signal }) =>
      api<{ tail: string; tail_truncated: boolean }>(url, signal),
    retry: false,
  });
  const tail = (log.data?.tail ?? "")
    .split("\n")
    .filter((line) => line !== "[unstructured diagnostic omitted]")
    .join("\n")
    .trimEnd();

  return (
    <details className="task-failure-log" open>
      <summary>诊断日志</summary>
      {log.isPending ? (
        <p role="status">正在读取诊断日志…</p>
      ) : log.isError ? (
        <p role="status">暂时无法读取诊断日志。</p>
      ) : tail ? (
        <pre tabIndex={0} aria-label="诊断日志内容">
          {tail}
        </pre>
      ) : (
        <p>日志片段中没有可展示的异常详情。</p>
      )}
      <a href={href} download>
        下载完整诊断日志
      </a>
      {log.data?.tail_truncated && <small> 页面显示日志末尾</small>}
    </details>
  );
}

function moveTabFocus(event: KeyboardEvent<HTMLElement>) {
  if (
    ![
      "ArrowUp",
      "ArrowDown",
      "ArrowLeft",
      "ArrowRight",
      "Home",
      "End",
    ].includes(event.key)
  )
    return;
  const buttons = Array.from(
    event.currentTarget.querySelectorAll<HTMLButtonElement>("[role=tab]"),
  );
  const current = buttons.findIndex(
    (button) => button === document.activeElement,
  );
  if (current < 0) return;
  event.preventDefault();
  const next =
    event.key === "Home"
      ? 0
      : event.key === "End"
        ? buttons.length - 1
        : (current +
            (["ArrowUp", "ArrowLeft"].includes(event.key) ? -1 : 1) +
            buttons.length) %
          buttons.length;
  buttons[next].focus();
  buttons[next].click();
}

function Extra({
  id,
  operation,
  trial,
  scopeLabels,
}: {
  id: string;
  operation: "evidence" | "stages" | "groups";
  trial?: string;
  scopeLabels: Record<string, string>;
}) {
  const result = useRead(
    path(id, operation, operation === "groups" ? { trial } : {}),
  );
  return (
    <>
      <ErrorMessage error={result.error} />
      {result.isPending ? (
        <div className="empty" role="status">
          正在读取测试信息…
        </div>
      ) : !result.data ? null : operation === "stages" ? (
        <Table
          rows={result.data?.items ?? []}
          columns={["stage", "plugin", "status", "duration_s"]}
        />
      ) : (
        <>
          {operation === "evidence" && (
            <>
              <CacheWarmupEvidence
                trials={result.data.trials}
                selectedTrial={trial}
                scopeLabels={scopeLabels}
              />
              <PrefixCacheEvidence
                trials={result.data.trials}
                selectedTrial={trial}
                scopeLabels={scopeLabels}
              />
            </>
          )}
          <Json value={result.data} />
        </>
      )}
      {result.data && (
        <Updated time={result.dataUpdatedAt} stale={!!result.error} />
      )}
    </>
  );
}

export default function Run({
  settings,
  fullResults = false,
}: {
  settings?: Settings;
  fullResults?: boolean;
}) {
  const navigate = useNavigate();
  const location = useLocation();
  const id = useParams().runId!;
  const [params, setParams] = useSearchParams();
  const summaryScope = useRef<HTMLSelectElement>(null);
  const panel = params.get("panel");

  const [paused, setPaused] = useState(false);
  const run = useRead(`/api/runs/${encodeURIComponent(id)}`);
  const row = run.data?.items?.[0];
  const hasResults = !!row && row.results_ready !== false;
  const trials = useRead(path(id, "trials"), hasResults);
  const view =
    fullResults || panel === "results"
      ? "results"
      : panel === "scene"
        ? "scene"
        : terminal(row?.status)
          ? "results"
          : "scene";
  const scopeLabels = useMemo(
    () =>
      Object.fromEntries([
        [id, "任务汇总"],
        ...(trials.data?.items ?? []).map((trial) => [
          text(trial.trial_id),
          trialLabel(trial),
        ]),
      ]),
    [id, trials.data?.items],
  );
  const query = Object.fromEntries(params);
  useEffect(() => {
    const next = new URLSearchParams(params);
    if (!fullResults && !panel && row) next.set("panel", view);
    const items = trials.data?.items;
    if (view === "scene" && !params.get("trial") && items?.length) {
      const current =
        items.find((item) =>
          ["preparing", "starting", "started", "running"].includes(
            text(item.status),
          ),
        ) ??
        items.find((item) => item.status !== "pending") ??
        items[0];
      next.set("trial", text(current.trial_id));
      next.delete("selected_turn");
      next.delete("timeline_page");
    }
    if (next.toString() !== params.toString())
      setParams(next, { replace: true });
  }, [fullResults, panel, row, view, params, trials.data, setParams]);
  const requestedSection = params.get("result_view");
  const resultSection =
    requestedSection === "metrics" ||
    requestedSection === "details" ||
    requestedSection === "charts"
      ? requestedSection
      : "analysis";
  const chartOverview =
    view === "results" &&
    (resultSection === "charts" || resultSection === "analysis");
  const finishedScene = view === "scene" && terminal(row?.status);
  const values = useRead(
    path(id, "metrics", {
      trial: chartOverview ? undefined : query.trial,
      window: query.window || "overall",
      preview:
        view === "scene" &&
        query.trial &&
        !finishedScene &&
        (!query.window || query.window === "overall")
          ? "scene"
          : undefined,
    }),
    hasResults,
    // A previously selected window may still have a mid-Run formal response.
    finishedScene ? { staleTime: 0 } : undefined,
  );
  const windows = useRead(
    path(id, "windows", {
      trial: view === "results" ? undefined : query.trial,
    }),
    hasResults,
  );
  const metricGroup =
    RESULT_METRIC_GROUPS.find(
      (group) => group.id === params.get("metric_group"),
    )?.id ?? "latency";
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const finishing =
    row?.managed_task === true &&
    terminal(row.status) &&
    row.process_state === "running";
  const active = !row || !terminal(row.status) || finishing;
  const refresh = useRefresh(active, id, !paused);
  const change = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    if (["trial", "from", "to", "status"].includes(key)) {
      next.delete("selected_turn");
      next.delete("timeline_page");
    }
    setParams(next);
  };
  const changeAnalysis = (values: Record<string, string>) => {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(values)) next.set(key, value);
    setParams(next, { replace: true });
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
    setParams(next);
  };
  const range = (a: number, b: number) => applyRange(String(a), String(b));
  const resetRange = () => {
    applyRange("", "");
  };
  const openDiagnostic = (relative?: string) => {
    navigate(
      taskHref(id, "diagnostics", params, {
        source: settings?.grafana_url ? (relative ?? "") : "",
        section: "",
      }),
      { state: { taskReturn: location.pathname + location.search } },
    );
  };
  const stats = useRead(
    path(id, "statistics", {
      trial: query.trial,
      window: query.window || "overall",
      view: query.view || "distribution",
    }),
    hasResults &&
      view === "results" &&
      resultSection === "details" &&
      !!expanded.statistics,
  );
  const trialsReady = hasResults && !!trials.data;
  const resultsReady = trialsReady && !!values.data;
  const resultLoading = !row ? (
    run.isPending ? (
      <div className="empty" role="status">
        正在读取测试状态…
      </div>
    ) : !run.error ? (
      <div className="empty" role="status">
        未找到这份测试任务记录。
      </div>
    ) : null
  ) : !resultsReady && !trials.error && !values.error ? (
    <div className="empty" role="status">
      正在读取轮次与统计结果…
    </div>
  ) : null;
  const refreshing =
    resultsReady &&
    (run.isFetching ||
      trials.isFetching ||
      values.isFetching ||
      windows.isFetching);
  const refreshFailed = !!(
    run.error ||
    trials.error ||
    values.error ||
    windows.error
  );
  const viewActions = (
    <div className="task-view-actions">
      {row && resultsReady && refreshing && !refreshFailed && (
        <span
          className="desk-refresh-message"
          role="status"
          title="当前显示已读取的结果"
        >
          正在刷新…
        </span>
      )}
      {row && active && (
        <button
          aria-pressed={paused}
          onClick={() => setPaused((value) => !value)}
        >
          {paused ? "继续更新" : "暂停更新"}
        </button>
      )}
      <TaskRefresh onRefresh={() => void refresh()} />
    </div>
  );
  const trialControl = (
    <label>
      测试轮次
      <select
        ref={summaryScope}
        value={query.trial || ""}
        onChange={(e) => change("trial", e.target.value)}
      >
        <option value="">全部轮次</option>
        {trials.data?.items?.map((trial) => (
          <option
            value={text(trial.trial_id)}
            key={text(trial.trial_id)}
            title={text(trial.name)}
          >
            {scopeLabels[text(trial.trial_id)]}
          </option>
        ))}
      </select>
    </label>
  );
  const metricControl = (
    <div className="run-metric-controls">
      <label
        title={
          values.data?.preview
            ? "实时预览基于本轮已保存的请求，每次刷新更新。请求吞吐按已观测的请求时段计算。"
            : "统计范围只影响汇总指标，曲线框选不会重算正式统计。"
        }
      >
        统计范围
        <select
          value={query.window || "overall"}
          onChange={(e) => change("window", e.target.value)}
        >
          {[
            ...new Set([
              "overall",
              ...(windows.data?.items ?? []).map((window) =>
                text(window.window),
              ),
            ]),
          ].map((window) => (
            <option key={window} value={window}>
              {windowLabel(window)}
            </option>
          ))}
        </select>
      </label>
      {values.data?.state != null && (
        <State
          value={values.data.state}
          label={values.data.preview ? "实时预览" : undefined}
        />
      )}
    </div>
  );
  const timeControl = (
    <div className="run-range-context" role="group" aria-label="当前曲线时段">
      <span>
        {params.has("from") || params.has("to")
          ? `${timeBound(query.from, "测试开始")} → ${timeBound(query.to, "测试结束")} · UTC`
          : "整个测试过程 · UTC"}
      </span>
      {(params.has("from") || params.has("to")) && (
        <button onClick={resetRange}>查看整个测试过程</button>
      )}
    </div>
  );
  const resultSummary = row && resultsReady && (
    <ResultSummary
      rows={values.data?.items ?? []}
      columns={params.get("columns")?.split(",")}
      onColumns={(columns) => changeAnalysis({ columns: columns.join(",") })}
      scope={query.trial ? "trial" : "run"}
      scopeId={query.trial || id}
      onTrial={(trial) => {
        change("trial", trial);
        summaryScope.current?.focus({ preventScroll: true });
      }}
      controls={
        <>
          {trialControl}
          {metricControl}
          <Link
            className="result-summary-requests"
            to={{
              pathname: `/runs/${encodeURIComponent(id)}/requests`,
              search: new URLSearchParams(
                query.trial ? { trial: query.trial } : {},
              ).toString(),
            }}
            title="查看所选轮次整个测试过程的请求"
          >
            {query.trial ? "查看本轮全部请求" : "查看全部请求"} ↗
          </Link>
          <Updated time={values.dataUpdatedAt} stale={!!values.error} />
        </>
      }
    />
  );
  const metricRows = values.data?.items ?? [];
  const recordedTrials = trials.data?.items ?? [];
  const hasRunMetrics = chartOverview && hasRunOverview(metricRows, id);
  const overviewTrial =
    query.trial ||
    (!hasRunMetrics ? text(recordedTrials[0]?.trial_id ?? "") : "");
  const performanceOverview = chartOverview && resultsReady && (
    <PerformanceOverview
      rows={metricRows}
      scope={overviewTrial ? "trial" : "run"}
      scopeId={overviewTrial || id}
    >
      {recordedTrials.length > 0 && (
        <label>
          测试轮次
          <select
            aria-label="关键指标轮次"
            value={overviewTrial}
            onChange={(event) => change("trial", event.target.value)}
          >
            {hasRunMetrics && <option value="">任务汇总</option>}
            {overviewTrial && !(overviewTrial in scopeLabels) && (
              <option value={overviewTrial}>当前轮次不可用</option>
            )}
            {recordedTrials.map((trial) => {
              const key = text(trial.trial_id);
              return (
                <option key={key} value={key}>
                  {scopeLabels[key]}
                </option>
              );
            })}
          </select>
        </label>
      )}
      {metricControl}
    </PerformanceOverview>
  );
  const runTotals = row && hasResults && (
    <div className="desk-run-totals" aria-label="任务累计请求结果">
      {row.partial_turn_counts === true && (
        <span title="只计入已写入的请求">部分结果</span>
      )}
      <span className="desk-total-success">
        累计成功<strong>{numeric(row.succeeded_turns) ?? "—"}</strong>
      </span>
      <span className="desk-total-failed">
        累计失败<strong>{numeric(row.failed_turns) ?? "—"}</strong>
      </span>
      <span>
        累计取消<strong>{numeric(row.cancelled_turns) ?? "—"}</strong>
      </span>
    </div>
  );
  const resultWorkspace = (
    <section className="results-workspace" aria-label="测试结果工作区">
      <div className="results-toolbar" aria-label="结果导航">
        <div
          className="task-section-tabs"
          role="tablist"
          aria-label="结果分析视图"
          onKeyDown={moveTabFocus}
        >
          {(
            [
              ["analysis", "轮次分析"],
              ["charts", "图表总览"],
              ["metrics", "指标统计"],
              ["details", "测试记录"],
            ] as const
          ).map(([section, label]) => (
            <button
              key={section}
              className="task-section-tab"
              role="tab"
              id={`result-mode-${section}`}
              aria-label={label}
              aria-controls="result-analysis-panel"
              aria-selected={resultSection === section}
              tabIndex={resultSection === section ? 0 : -1}
              onClick={() => change("result_view", section)}
            >
              {label}
            </button>
          ))}
        </div>
        {viewActions}
      </div>
      <div
        className="results-content"
        data-section={resultSection}
        id="result-analysis-panel"
        role="tabpanel"
        aria-labelledby={`result-mode-${resultSection}`}
      >
        {resultSection === "metrics" && (
          <header className="results-context" aria-label="测试结果范围">
            <h2>
              {
                RESULT_METRIC_GROUPS.find((group) => group.id === metricGroup)
                  ?.label
              }
            </h2>
            <label>
              指标分组
              <select
                value={metricGroup}
                onChange={(e) => change("metric_group", e.target.value)}
              >
                {RESULT_METRIC_GROUPS.map((group) => (
                  <option key={group.id} value={group.id}>
                    {group.label}
                  </option>
                ))}
              </select>
            </label>
          </header>
        )}
        {(!row || resultSection !== "details") && resultLoading}
        {performanceOverview}
        {resultSection === "charts" && resultsReady && (
          <ChartBoundary>
            <Suspense fallback={<div className="empty">加载结果图表…</div>}>
              <ResultDashboard
                id={id}
                trials={trials.data?.items ?? []}
                rows={values.data?.items ?? []}
                scopeLabels={scopeLabels}
                selectedTrial={overviewTrial || undefined}
                onTrial={(trial) => change("trial", trial)}
                window={query.window || "overall"}
                state={text(values.data?.state)}
              />
            </Suspense>
          </ChartBoundary>
        )}
        {resultSection === "metrics" && resultsReady && (
          <>
            {resultSummary}
            <ResultMetrics
              key={`${id}-${query.trial}-${query.window}-${metricGroup}`}
              rows={values.data?.items ?? []}
              group={metricGroup}
              scopeLabels={scopeLabels}
            />
            <div className="results-updated">
              <Updated time={values.dataUpdatedAt} stale={!!values.error} />
            </div>
          </>
        )}
        {resultSection === "analysis" &&
          resultsReady &&
          (!trials.data?.items?.length ? (
            <p role="status">尚未保存轮次结果。</p>
          ) : (
            <>
              <MetricExplorer
                id={id}
                trials={trials.data?.items ?? []}
                rows={values.data?.items ?? []}
                params={params}
                onChange={changeAnalysis}
              />
              {runTotals}
            </>
          ))}
        {row && resultSection === "details" && (
          <Panel title="详细统计与测试信息">
            <RunDownloads key={id} id={id} row={row} />
            {(["statistics", "evidence", "stages", "groups"] as const).map(
              (op) => (
                <details
                  key={op}
                  onToggle={(e) => {
                    const open = e.currentTarget.open;
                    setExpanded((old) => ({ ...old, [op]: open }));
                  }}
                >
                  <summary>
                    {
                      (
                        {
                          statistics: "查看完整统计数据（高级）",
                          evidence: "查看测试条件与结果可信度",
                          stages: "查看各执行阶段的状态与耗时",
                          groups: "按请求特征查看分组结果",
                        } as Record<string, string>
                      )[op]
                    }
                  </summary>
                  {expanded[op] &&
                    (op === "statistics" ? (
                      <>
                        <label>
                          统计内容
                          <select
                            value={query.view || "distribution"}
                            onChange={(e) => change("view", e.target.value)}
                          >
                            <option value="distribution">常用分布统计</option>
                            <option value="distribution_full">
                              完整分布统计
                            </option>
                            <option value="means">常用平均值</option>
                            <option value="means_all">全部平均值</option>
                            <option value="scalar">单项指标</option>
                            <option value="compare">测试轮次对比</option>
                            <option value="groups">请求特征分组</option>
                            <option value="repetitions">重复测试统计</option>
                          </select>
                        </label>
                        <ErrorMessage error={stats.error} />
                        {stats.isPending ? (
                          <div className="empty" role="status">
                            正在读取统计数据…
                          </div>
                        ) : stats.data ? (
                          <Json value={stats.data} />
                        ) : null}
                        <p className="muted">
                          原始指标记录保留数据来源、计算规则和统计范围，供核对结果。
                        </p>
                        {values.data && (
                          <Json value={values.data.items ?? []} />
                        )}
                      </>
                    ) : (
                      <Extra
                        id={id}
                        operation={op}
                        trial={query.trial}
                        scopeLabels={scopeLabels}
                      />
                    ))}
                </details>
              ),
            )}
          </Panel>
        )}
      </div>
    </section>
  );
  const lifecycle = row && (
    <RunStages
      id={id}
      run={row}
      trials={trials.data?.items ?? []}
      stale={!!run.error || !!trials.error}
      paused={paused}
    />
  );
  const header = (
    <header className="desk-header">
      <div className="desk-identity">
        <div className="desk-title">
          <h2 title={row ? text(row.name) : undefined}>
            {row ? text(row.name) : "测试任务"}
          </h2>
          {row && <State value={row.status} label={taskLabel(row.status)} />}
        </div>
      </div>
      <div className="desk-header-actions">
        {row?.managed_task === true &&
          settings?.control_enabled &&
          row.process_state === "running" && (
            <StopTask id={id} name={text(row.name)} />
          )}
        <TaskInfo id={id} task={row}>
          {row?.managed_task === true && settings?.control_enabled && (
            <DeleteTask
              id={id}
              name={text(row.name)}
              blockedReason={
                finishing
                  ? "收尾仍在进行，结束后即可删除。"
                  : active
                    ? "请先停止测试，等待任务结束后再删除。"
                    : undefined
              }
            />
          )}
        </TaskInfo>
      </div>
    </header>
  );

  const failureLog = row?.status === "failed" &&
    row.managed_task === true &&
    row.log_available === true && <TaskFailureLog key={id} id={id} />;

  if (row?.results_ready === false) {
    return (
      <div className="run-workbench run-desk">
        {header}
        <section className="panel" aria-label="任务启动状态">
          <div className="task-view-toolbar">
            <h2>
              {row.status === "failed"
                ? "任务启动失败"
                : row.status === "cancelled"
                  ? "任务已停止"
                  : "正在准备测试…"}
            </h2>
            {viewActions}
          </div>
          <p role="status">
            {row.status === "failed"
              ? taskFailureReason(row.failure_reason)
              : terminal(row.status)
                ? "任务已结束，尚未生成测试结果。"
                : "首次结果写入后，本页将自动显示测试进度。"}
          </p>
          {failureLog}
          {row.launch_available === true && (
            <RunDownloads key={id} id={id} row={row} />
          )}
          <ErrorMessage error={run.error} />
        </section>
      </div>
    );
  }
  return (
    <div
      className={`run-workbench run-desk ${view === "results" ? "desk-detail-page" : ""}`}
    >
      {header}
      <TaskNavigation id={id} active={view} params={params}>
        <ErrorMessage error={run.error} />
        <ErrorMessage error={trials.error} />
        <ErrorMessage error={values.error} />
        <ErrorMessage error={windows.error} />
        {row && resultsReady && refreshFailed && (
          <div className="muted" role="status">
            更新失败，当前显示上次成功读取的结果。
          </div>
        )}
        {(row?.status === "cancelled" || row?.status === "failed") && (
          <div
            className={`notice ${row.status === "failed" ? "error" : "warning"}`}
            role="status"
          >
            {row.status === "failed" ? "测试失败" : "测试已停止"}
            ，仅保留已保存的结果，不能作为完整测试结论。
            {row.status === "failed" && (
              <div>
                <strong>失败原因</strong> ·{" "}
                {taskFailureReason(row.failure_reason)}
              </div>
            )}
          </div>
        )}
        {failureLog}
        {row?.detail_state === "expired" && (
          <p className="notice" role="status">
            请求明细已超过七天保留期，汇总结果仍可查看。
          </p>
        )}
        {view === "results" ? (
          resultWorkspace
        ) : (
          <>
            <div className="task-view-toolbar">
              <h2 className="task-content-heading">压测现场</h2>
              {viewActions}
            </div>
            <section className="desk-main" aria-label="压测主舞台">
              <div id="run-stage-panel" role="region" aria-label="现场监控内容">
                {!row || !trialsReady ? (
                  resultLoading
                ) : (
                  <>
                    {paused && (
                      <p className="notice" role="status">
                        已暂停自动更新。筛选、请求回放与手动刷新仍可使用。
                      </p>
                    )}
                    <RunScene
                      id={id}
                      run={row}
                      trials={trials.data?.items ?? []}
                      metrics={values.data?.items ?? []}
                      paused={paused}
                      params={params}
                      onTrial={(trial) => change("trial", trial)}
                      onSettings={changeAnalysis}
                      onRange={range}
                      onDiagnostic={openDiagnostic}
                      metricControls={metricControl}
                      timeControls={
                        <>
                          {timeControl}
                          <details className="scene-time-editor">
                            <summary>设置精确时段</summary>
                            <TimeRangeForm
                              key={`${query.from}-${query.to}`}
                              from={query.from}
                              to={query.to}
                              defaultFrom={numeric(row?.start_ms)}
                              defaultTo={numeric(row?.end_ms)}
                              onApply={applyRange}
                              onReset={resetRange}
                            >
                              <p className="muted">
                                使用毫秒时间戳；留空查看整个测试过程，结束时间可填
                                now。
                              </p>
                            </TimeRangeForm>
                          </details>
                        </>
                      }
                    />
                  </>
                )}
              </div>
            </section>
            {lifecycle}
            {runTotals}
          </>
        )}
        {row && (view === "scene" || resultSection === "analysis") && (
          <DiagnosticsDisclosure id={id} params={params} settings={settings} />
        )}
      </TaskNavigation>
    </div>
  );
}
