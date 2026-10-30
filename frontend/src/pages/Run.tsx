import {
  lazy,
  Suspense,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import CopyButton from "../CopyButton";
import {
  Link,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import {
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
import DeskDiagnostics from "../DeskDiagnostics";
import "../run-desk.css";
import RunScene from "../RunScene";
import { RunLoadView, SceneMetricPreview } from "../SceneCharts";
import RunSwitcher from "../RunSwitcher";
import RunStages from "../RunStages";
import ResultSummary from "../ResultSummary";
import MetricExplorer from "../MetricExplorer";
import ResultMetrics, { RESULT_METRIC_GROUPS } from "../ResultMetrics";
import "../results.css";
import { windowLabel, trialLabel } from "../labels";
const ResultDashboard = lazy(() => import("../ResultDashboard"));

function timeBound(value: string | undefined, empty: string) {
  if (!value) return empty;
  if (value === "now") return "当前时间";
  const date = new Date(Number(value));
  return Number.isFinite(date.getTime())
    ? date.toISOString().replace("T", " ").replace(".000Z", "").replace("Z", "")
    : value;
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
}: {
  id: string;
  operation: "evidence" | "stages" | "groups";
  trial?: string;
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
        <Json value={result.data} />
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
  const id = useParams().runId!;
  const [params, setParams] = useSearchParams();
  const summaryScope = useRef<HTMLSelectElement>(null);
  const panel = params.get("panel");

  const setView = (nextView: "scene" | "results") => {
    const next = new URLSearchParams(params);
    next.set("panel", nextView);
    setParams(next);
  };
  const [paused, setPaused] = useState(false);
  const run = useRead(`/api/runs/${encodeURIComponent(id)}`);
  const trials = useRead(path(id, "trials"));
  const row = run.data?.items?.[0];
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
    if (view !== "scene" || params.get("trial") || !trials.data?.items?.length)
      return;
    const items = trials.data.items;
    const current =
      items.find((item) =>
        ["preparing", "starting", "started", "running"].includes(
          text(item.status),
        ),
      ) ??
      items.find((item) => item.status !== "pending") ??
      items[0];
    const next = new URLSearchParams(params);
    next.set("trial", text(current.trial_id));
    next.delete("selected_turn");
    next.delete("timeline_page");
    setParams(next, { replace: true });
  }, [view, params, trials.data, setParams]);
  const requestedSection = params.get("result_view");
  const resultSection =
    requestedSection === "metrics" || requestedSection === "details"
      ? requestedSection
      : "charts";
  const chartOverview =
    view === "results" && (!fullResults || resultSection === "charts");
  const values = useRead(
    path(id, "metrics", {
      trial: !fullResults || chartOverview ? undefined : query.trial,
      window: query.window || "overall",
    }),
    !!row,
  );
  const windows = useRead(path(id, "windows", { trial: query.trial }), !!row);
  const metricGroup =
    RESULT_METRIC_GROUPS.find(
      (group) => group.id === params.get("metric_group"),
    )?.id ?? "latency";
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const refresh = useRefresh(!row || !terminal(row.status), id, !paused);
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
    const next = new URLSearchParams(params);
    if (relative) next.set("source", relative);
    navigate(`/runs/${encodeURIComponent(id)}/diagnostics?${next}`);
  };
  const stats = useRead(
    path(id, "statistics", {
      trial: query.trial,
      window: query.window || "overall",
      view: query.view || "distribution",
    }),
    fullResults && resultSection === "details" && !!expanded.statistics,
  );
  const resultsReady = !!row && !!trials.data && !!values.data;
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
      <label title="统计范围只影响汇总指标，曲线框选不会重算正式统计。">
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
      {values.data?.state != null && <State value={values.data.state} />}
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
  const resultWorkspace = (
    <section className="results-workspace" aria-label="测试结果工作区">
      <div className="results-toolbar" aria-label="结果导航">
        <div
          className="results-mode-nav"
          role="tablist"
          aria-label="结果分析视图"
          onKeyDown={moveTabFocus}
        >
          {(
            [
              ["charts", "图表总览", "负载与最终表现"],
              ["metrics", "指标统计", "按类别查看正式结果"],
              ["details", "测试信息", "条件、采集与原始数据"],
            ] as const
          ).map(([section, label, description]) => (
            <button
              key={section}
              role="tab"
              id={`result-mode-${section}`}
              aria-label={label}
              aria-controls="result-analysis-panel"
              aria-selected={resultSection === section}
              tabIndex={resultSection === section ? 0 : -1}
              onClick={() => change("result_view", section)}
            >
              <strong>{label}</strong>
              <small>{description}</small>
            </button>
          ))}
        </div>
        {resultSection === "metrics" && (
          <div className="results-group-nav" role="group" aria-label="指标分组">
            {RESULT_METRIC_GROUPS.map((group) => (
              <button
                key={group.id}
                aria-pressed={metricGroup === group.id}
                title={group.description}
                onClick={() => change("metric_group", group.id)}
              >
                {group.label}
                <span aria-hidden="true">↗</span>
              </button>
            ))}
          </div>
        )}
      </div>
      <div
        className="results-content"
        data-section={resultSection}
        id="result-analysis-panel"
        role="tabpanel"
        aria-labelledby={`result-mode-${resultSection}`}
      >
        <header className="results-context" aria-label="测试结果范围">
          <div>
            <span className="results-kicker">
              {resultSection === "metrics"
                ? "统计矩阵"
                : resultSection === "charts"
                  ? "最终结果"
                  : "结果依据"}
            </span>
            <h2>
              {resultSection === "metrics"
                ? RESULT_METRIC_GROUPS.find((group) => group.id === metricGroup)
                    ?.label
                : resultSection === "charts"
                  ? "负载与最终表现"
                  : "测试信息"}
            </h2>
            <p>
              {resultSection === "metrics"
                ? "指标横向对照，Mean 与分位值纵向比较。"
                : resultSection === "charts"
                  ? "按并发或请求速率对照各轮次；运行过程在压测现场查看。"
                  : "查看本次测试的条件、统计口径与记录。"}
            </p>
          </div>
        </header>
        {(!row || resultSection !== "details") && resultLoading}
        {resultSection === "charts" && resultsReady && (
          <ChartBoundary>
            <Suspense fallback={<div className="empty">加载结果图表…</div>}>
              <ResultDashboard
                id={id}
                trials={trials.data?.items ?? []}
                rows={values.data?.items ?? []}
                scopeLabels={scopeLabels}
                selectedTrial={query.trial}
                onTrial={(trial) => change("trial", trial)}
                window={query.window || "overall"}
                state={text(values.data?.state)}
              />
            </Suspense>
          </ChartBoundary>
        )}
        {resultSection === "metrics" && resultsReady && (
          <>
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
        {row && resultSection === "details" && (
          <Panel title="详细统计与测试信息">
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
                      <Extra id={id} operation={op} trial={query.trial} />
                    ))}
                </details>
              ),
            )}
          </Panel>
        )}
      </div>
    </section>
  );
  return (
    <div
      className={`run-workbench run-desk ${fullResults ? "desk-detail-page" : ""}`}
    >
      <header className="desk-header">
        <div className="desk-identity">
          <div className="run-breadcrumb">
            <Link to="/runs">测试中心</Link>
            <RunSwitcher id={id} name={row ? text(row.name) : undefined} />
          </div>
          <div className="desk-title">
            <h1>{row ? text(row.name) : "测试任务"}</h1>
            {row && <State value={row.status} />}
          </div>
        </div>
        {row && (
          <div className="desk-run-totals" aria-label="任务累计请求结果">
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
        )}
        <div className="desk-header-actions">
          {row && !terminal(row.status) && (
            <button
              aria-pressed={paused}
              onClick={() => setPaused((value) => !value)}
            >
              {paused ? "继续更新" : "暂停更新"}
            </button>
          )}
          <button onClick={() => void refresh()}>刷新</button>
          <details className="run-task-actions">
            <summary>任务信息</summary>
            <div className="run-task-menu">
              <span className="identity">{id}</span>
              <CopyButton key={id} value={id} label="复制任务编号" />
              <Link
                to={`/compare?${new URLSearchParams({ baseline: id, ...(query.trial ? { baseline_trial: query.trial } : {}), ...(query.from ? { from: query.from } : {}), ...(query.to ? { to: query.to } : {}) })}`}
              >
                比较结果 ↗
              </Link>
            </div>
          </details>
        </div>
      </header>
      <ErrorMessage error={run.error} />
      <ErrorMessage error={trials.error} />
      <ErrorMessage error={values.error} />
      <ErrorMessage error={windows.error} />
      {row && resultsReady && (refreshing || refreshFailed) && (
        <div className="muted" role="status">
          {refreshing
            ? "正在刷新测试数据，当前显示已读取的结果。"
            : "更新失败，当前显示上次成功读取的结果。"}
        </div>
      )}
      {(row?.status === "cancelled" || row?.status === "failed") && (
        <div
          className={`notice ${row.status === "failed" ? "error" : "warning"}`}
          role="status"
        >
          {row.status === "failed" ? "测试失败" : "测试已取消"}
          ，仅保留已保存的结果，不能作为完整测试结论。
        </div>
      )}
      {!fullResults && row && (
        <RunStages
          id={id}
          run={row}
          trials={trials.data?.items ?? []}
          stale={!!run.error || !!trials.error}
          paused={paused}
          compact
        />
      )}
      {fullResults ? (
        <>
          <Link
            className="desk-back"
            to={`/runs/${encodeURIComponent(id)}?${params}`}
          >
            ← 返回工作台
          </Link>
          {resultSummary}
          {resultSection === "charts" && (
            <RunLoadView
              id={id}
              trials={trials.data?.items ?? []}
              params={params}
              scopeLabels={scopeLabels}
              active={!!row && !terminal(row.status)}
              paused={paused}
            />
          )}
          {resultWorkspace}
        </>
      ) : (
        <>
          <section className="desk-main" aria-label="压测主舞台">
            <header className="desk-section-head">
              <div>
                <h2>测试视图</h2>
              </div>
              <div
                className="desk-stage-tabs"
                role="tablist"
                aria-label="主舞台视图"
                onKeyDown={moveTabFocus}
              >
                <button
                  role="tab"
                  id="run-stage-scene"
                  aria-controls="run-stage-panel"
                  aria-selected={view === "scene"}
                  tabIndex={view === "scene" ? 0 : -1}
                  onClick={() => setView("scene")}
                >
                  压测现场
                </button>
                <button
                  role="tab"
                  id="run-stage-results"
                  aria-controls="run-stage-panel"
                  aria-selected={view === "results"}
                  tabIndex={view === "results" ? 0 : -1}
                  onClick={() => setView("results")}
                >
                  测试结果
                </button>
              </div>
              <Link
                className="desk-more"
                to={`/runs/${encodeURIComponent(id)}/results?${params}`}
              >
                全部图表与统计 ↗
              </Link>
            </header>
            <div
              id="run-stage-panel"
              role="tabpanel"
              aria-labelledby={`run-stage-${view}`}
            >
              {!row || !resultsReady ? (
                resultLoading
              ) : view === "scene" ? (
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
                    updatedAt={values.dataUpdatedAt}
                    stale={!!values.error}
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
              ) : (
                <>
                  {resultSummary}
                  <ChartBoundary>
                    <Suspense
                      fallback={<div className="empty">加载结果图表…</div>}
                    >
                      <MetricExplorer
                        trials={trials.data?.items ?? []}
                        rows={values.data?.items ?? []}
                        params={params}
                        onChange={changeAnalysis}
                      />
                    </Suspense>
                  </ChartBoundary>
                  <details className="result-process-details">
                    <summary>查看各轮次过程曲线</summary>
                    <RunLoadView
                      id={id}
                      trials={trials.data?.items ?? []}
                      params={params}
                      scopeLabels={scopeLabels}
                      active={!terminal(row.status)}
                      paused={paused}
                    />
                  </details>
                </>
              )}
            </div>
          </section>
          {row && (
            <DeskDiagnostics
              id={id}
              params={params}
              settings={settings}
              activity={
                <section
                  className="desk-activity"
                  aria-label={view === "scene" ? "更多过程指标" : "吞吐摘要"}
                >
                  {view === "scene" && (
                    <header className="desk-panel-heading">
                      <h2>更多过程指标</h2>
                      <span>所选轮次与时段</span>
                    </header>
                  )}
                  <ChartBoundary>
                    {view === "scene" ? (
                      <SceneMetricPreview
                        id={id}
                        params={params}
                        scopeLabels={scopeLabels}
                        onRange={range}
                      />
                    ) : !resultsReady ? null : (
                      <Suspense
                        fallback={<div className="empty">加载吞吐图…</div>}
                      >
                        <ResultDashboard
                          presentation="support"
                          id={id}
                          trials={trials.data?.items ?? []}
                          rows={values.data?.items ?? []}
                          scopeLabels={scopeLabels}
                          selectedTrial={query.trial}
                          onTrial={(trial) => change("trial", trial)}
                          window={query.window || "overall"}
                          state={text(values.data?.state)}
                        />
                      </Suspense>
                    )}
                  </ChartBoundary>
                </section>
              }
            />
          )}
        </>
      )}
    </div>
  );
}
