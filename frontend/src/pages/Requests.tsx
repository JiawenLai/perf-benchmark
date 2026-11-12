import { useEffect, useLayoutEffect, useRef, useState } from "react";
import CopyButton from "../CopyButton";
import { QualityTurnView } from "../ResponseQuality";
import TaskNavigation from "../TaskNavigation";
import { Link, useParams, useSearchParams } from "react-router-dom";
import {
  ApiError,
  grafanaLink,
  numeric,
  path,
  text,
  terminal,
  usePageCache,
  useRead,
  useRefresh,
  type Row,
  type Settings,
} from "../api";
import {
  ErrorMessage,
  Json,
  Pager,
  Panel,
  State,
  Table,
  Updated,
} from "../components";
import DiagnosticFrame, { DiagnosticScopeNote } from "../DiagnosticFrame";
import { fieldLabel, metricHelp, reasonLabel, stateLabel } from "../labels";
import { runListReturn } from "../workspace-navigation";
import "../requests.css";
import "../task-detail.css";

type RequestMetric = "ttft" | "tpot" | "e2e";
const requestNumber = new Intl.NumberFormat("zh-CN", {
  maximumSignificantDigits: 6,
});
const countNumber = new Intl.NumberFormat("zh-CN");
const advancedKeys = [
  "from",
  "to",
  "session_id",
  "turn_id",
  "page_size",
  "offset",
] as const;
type AdvancedDraft = Record<(typeof advancedKeys)[number], string>;
function advancedDraft(params: URLSearchParams): AdvancedDraft {
  return Object.fromEntries(
    advancedKeys.map((key) => [
      key,
      params.get(key) ??
        (key === "page_size" ? "50" : key === "offset" ? "0" : ""),
    ]),
  ) as AdvancedDraft;
}

function metricText(row: Row, name: RequestMetric) {
  const value = numeric(row[name]);
  const unit = row[`${name}_unit`];
  return value === null
    ? `不可用 · ${reasonLabel(row[`${name}_reason`] ?? "未记录可用测量")}`
    : `${requestNumber.format(value)} ${typeof unit === "string" && unit.trim() ? unit : "单位未记录"}`;
}

function RequestMetricValue({ row, name }: { row: Row; name: RequestMetric }) {
  const available = numeric(row[name]) !== null;
  return (
    <span className="request-metric" data-metric={name}>
      {available ? (
        <strong>{metricText(row, name)}</strong>
      ) : (
        <span className="request-unavailable">
          <span>不可用</span>
          <small title={text(row[`${name}_reason`])}>
            {reasonLabel(row[`${name}_reason`] ?? "未记录可用测量")}
          </small>
        </span>
      )}
    </span>
  );
}

type TraceSelection = {
  relative: string;
  label: string;
  trial?: string;
  from?: string;
  to?: string;
};

function Detail({
  id,
  turn,
  params,
  update,
  settings,
  qualityEnabled,
  trace,
  changeTrace,
  onClose,
}: {
  id: string;
  turn: string;
  params: URLSearchParams;
  update: (key: string, value: string) => void;
  settings?: Settings;
  qualityEnabled: boolean;
  trace: TraceSelection | null;
  changeTrace: (trace: TraceSelection | null) => void;
  onClose: () => void;
}) {
  const offset = Math.max(0, Number(params.get("attempt_offset")) || 0);
  const detail = useRead(path(id, "turn", { turn_id: turn }));
  const attemptsPath = path(id, "attempts", {
    turn_id: turn,
    offset,
    page_size: 50,
  });
  const attempts = useRead(attemptsPath, !trace);
  usePageCache(`/api/runs/${encodeURIComponent(id)}`, "attempts", attemptsPath);
  const [evidenceOpen, setEvidenceOpen] = useState(false);
  const evidence = useRead(
    path(id, "server-evidence", { turn_id: turn }),
    evidenceOpen && !trace,
  );
  const row = detail.data?.items?.[0];
  const timeZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const traceBase =
    settings?.tempo_available === false ? null : settings?.grafana_url;
  const traceUnavailable =
    settings?.tempo_available === false
      ? "请求 Trace 后端当前不可用"
      : settings?.grafana_available === false
        ? "Grafana 当前不可用"
        : "尚未配置监控服务地址";
  const link = grafanaLink(traceBase, row?.trace_url, timeZone, params, id);
  const traceParams = new URLSearchParams(params);
  if (trace?.trial) traceParams.set("trial", trace.trial);
  if (trace?.from && !traceParams.has("from"))
    traceParams.set("from", trace.from);
  if (trace?.to && !traceParams.has("to")) traceParams.set("to", trace.to);
  const selectedUrl = grafanaLink(
    traceBase,
    trace?.relative,
    timeZone,
    traceParams,
    id,
  );
  const selectedLink = selectedUrl ? new URL(selectedUrl) : undefined;
  const sessionId =
    (typeof row?.session_id === "string" && row.session_id) ||
    params.get("session_id") ||
    undefined;
  const selectTrace = (item: Row, label: string) => {
    if (typeof item.trace_url === "string")
      changeTrace({
        relative: item.trace_url,
        label,
        trial: typeof item.trial_id === "string" ? item.trial_id : undefined,
        from:
          typeof item.start_ms === "number" ? String(item.start_ms) : undefined,
        to: typeof item.end_ms === "number" ? String(item.end_ms) : undefined,
      });
  };
  return (
    <Panel title="请求详情" aside={<button onClick={onClose}>关闭详情</button>}>
      <ErrorMessage error={detail.error} />
      <ErrorMessage error={attempts.error} />
      {detail.isPending && !detail.error && (
        <p role="status">正在读取请求详情…</p>
      )}
      <DiagnosticScopeNote sessionId={sessionId} />
      {trace && row ? (
        <>
          <div className="toolbar">
            <button onClick={() => changeTrace(null)}>返回请求详情</button>
            <span>{trace.label} · 请求链路</span>
          </div>
          <DiagnosticFrame
            url={selectedLink?.href}
            title={`${trace.label} · 请求链路`}
            unavailable={
              traceBase
                ? "没有可用的请求链路链接。"
                : `${traceUnavailable}，暂时无法查看请求链路。`
            }
          />
        </>
      ) : (
        <>
          {row && (
            <>
              <p className="request-detail-identity">
                <strong>
                  {row.request == null || row.request === ""
                    ? turn
                    : text(row.request)}
                </strong>
                <span className="identity">{turn}</span>
              </p>
              <dl className="request-detail-facts" aria-label="请求来源与用量">
                {[
                  ["来源记录", row.source_record],
                  ["输入 Token", row.input_tokens],
                  ["输出 Token", row.output_tokens],
                  ["缓存 Token", row.cached_tokens],
                ].map(([label, value]) => (
                  <div key={String(label)}>
                    <dt>{String(label)}</dt>
                    <dd>
                      {numeric(value) === null
                        ? "未记录"
                        : countNumber.format(Number(value))}
                    </dd>
                  </div>
                ))}
              </dl>
              <p className="muted">
                来源记录按输入数据顺序计数；Token
                用量来自服务端上报，未记录不代表零。
              </p>
              <div className="toolbar">
                <span>数据来源记录 {text(row.source_record)}</span>
                {link ? (
                  <button onClick={() => selectTrace(row, "当前请求")}>
                    查看请求链路
                  </button>
                ) : (
                  <span className="muted">
                    {traceBase ? "此请求没有可用的链路数据" : traceUnavailable}
                  </span>
                )}
              </div>
              <Table
                label="请求指标"
                rows={detail.data?.metrics ?? []}
                columns={[
                  "metric",
                  "statistic",
                  "value",
                  "unit",
                  "availability",
                  "reason",
                ]}
              />
              <details>
                <summary>查看请求信息与数据来源（高级）</summary>
                <p className="muted">
                  这里保留请求标识、数据来源和指标计算规则，用于精确筛选与核对。
                  数据来源记录：
                  {text(row.source_record)}。
                </p>
                <CopyButton key={turn} value={turn} label="复制请求 ID" />
                <Json value={{ request: row, metrics: detail.data?.metrics }} />
              </details>
            </>
          )}
          <h3>全部执行记录</h3>
          <QualityTurnView id={id} turn={turn} enabled={qualityEnabled} />
          <p className="muted">
            重试时，一个请求会有多条执行记录。重试等待时间可能依赖上一页的记录，
            缺少信息时会显示对应状态。首个输出耗时是客户端观测值，不等同于服务端处理输入的耗时。
          </p>
          <Table
            rows={(attempts.data?.items ?? []).map((item) => ({
              ...item,
              e2e: metricText(item, "e2e"),
              ttft: metricText(item, "ttft"),
              tpot: metricText(item, "tpot"),
            }))}
            columns={[
              "attempt",
              "status",
              "e2e",
              "ttft",
              "tpot",
              "retry_wait_ms",
              "retry_wait_state",
              "context_page_state",
            ]}
            label="执行记录"
            action={(item) =>
              grafanaLink(traceBase, item.trace_url, timeZone, params, id) ? (
                <button
                  onClick={() =>
                    selectTrace(item, `第 ${text(item.attempt)} 条执行记录`)
                  }
                >
                  查看本次执行链路
                </button>
              ) : (
                <span className="muted">
                  {traceBase
                    ? "此执行记录没有可用的链路数据"
                    : traceUnavailable}
                </span>
              )
            }
          />
          <nav aria-label="执行记录分页">
            <Pager
              offset={offset}
              size={50}
              total={attempts.data?.total ?? 0}
              onPage={(n) => update("attempt_offset", String(n))}
            />
          </nav>
          <details>
            <summary>查看精确计时与执行指标</summary>
            <Json
              value={{
                timings: attempts.data?.timings,
                metrics: attempts.data?.metrics,
              }}
            />
          </details>
          <details
            open={evidenceOpen}
            onToggle={(e) => setEvidenceOpen(e.currentTarget.open)}
          >
            <summary>查看服务端链路数据（高级）</summary>
            <p className="muted">
              这里核对是否采集到服务端的处理过程；客户端链路不能单独证明服务端耗时。
            </p>
            {evidenceOpen && (
              <>
                <ErrorMessage error={evidence.error} />
                <Json value={evidence.data} />
              </>
            )}
          </details>
          <Updated time={attempts.dataUpdatedAt} stale={!!attempts.error} />
        </>
      )}
    </Panel>
  );
}

export default function Requests({ settings }: { settings?: Settings }) {
  const id = useParams().runId!;
  const [params, setParams] = useSearchParams();
  const triggers = useRef(new Map<string, HTMLButtonElement>());
  const refreshButton = useRef<HTMLButtonElement>(null);
  const returnFocus = useRef<string | null>(null);
  const lastRevealed = useRef<string | null>(null);
  const detailRegion = useRef<HTMLElement>(null);
  const [traceSelection, setTraceSelection] = useState<{
    scope: string;
    trace: TraceSelection;
  } | null>(null);
  const trace =
    traceSelection?.scope === params.toString() ? traceSelection.trace : null;
  const query = Object.fromEntries(params);
  const [draft, setDraft] = useState(() => advancedDraft(params));
  const [filterError, setFilterError] = useState("");
  useEffect(() => {
    setDraft(advancedDraft(params));
    setFilterError("");
  }, [
    query.from,
    query.to,
    query.session_id,
    query.turn_id,
    query.page_size,
    query.offset,
  ]);
  const navigationScope = new URLSearchParams(params);
  for (const key of [
    "offset",
    "page_size",
    "attempt_offset",
    "section",
    "source",
  ])
    navigationScope.delete(key);
  const sceneScope = new URLSearchParams(navigationScope);
  sceneScope.set("panel", "scene");
  useEffect(() => {
    if (!query.selected_turn && returnFocus.current) {
      (
        triggers.current.get(returnFocus.current) ?? refreshButton.current
      )?.focus();
      returnFocus.current = null;
    }
  }, [query.selected_turn]);
  const offset = Math.max(0, Number(query.offset) || 0);
  const size = Number(query.page_size) || 50;
  const advancedFilterCount =
    ["from", "to", "session_id", "turn_id"].filter((key) => query[key]).length +
    (offset > 0 ? 1 : 0);
  const run = useRead(`/api/runs/${encodeURIComponent(id)}`);
  const trials = useRead(path(id, "trials"), !trace);
  const pagePath = path(id, "requests", {
    trial: query.trial,
    status: query.status,
    turn_id: query.turn_id,
    session_id: query.session_id,
    from: query.from,
    to: query.to,
    offset: query.offset ?? 0,
    page_size: query.page_size ?? 50,
  });
  const page = useRead(pagePath, !trace);
  const detailUnavailable =
    page.error instanceof ApiError &&
    [404, 409, 410].includes(page.error.status);
  useLayoutEffect(() => {
    if (!query.selected_turn) {
      lastRevealed.current = null;
      return;
    }
    const selection = `${id}:${query.selected_turn}`;
    if (lastRevealed.current === selection) return;
    const frame = requestAnimationFrame(() => {
      const heading = detailRegion.current?.querySelector("h2");
      if (!heading) return;
      lastRevealed.current = selection;
      heading.scrollIntoView({ block: "nearest", behavior: "instant" });
    });
    return () => cancelAnimationFrame(frame);
  }, [id, query.selected_turn, page.data]);
  usePageCache(`/api/runs/${encodeURIComponent(id)}`, "requests", pagePath);
  useRefresh(
    !run.data?.items?.[0] || !terminal(run.data.items[0].status),
    id,
    !trace,
  );
  const change = (key: string, value: string) => {
    setTraceSelection(null);
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    if (!["offset", "selected_turn", "attempt_offset"].includes(key))
      next.set("offset", "0");
    if (key === "selected_turn") next.set("attempt_offset", "0");
    setParams(next);
  };
  const edit = (key: keyof AdvancedDraft, value: string) => {
    setDraft((current) => ({ ...current, [key]: value }));
    setFilterError("");
  };
  const applyAdvanced = () => {
    const values = Object.fromEntries(
      Object.entries(draft).map(([key, value]) => [key, value.trim()]),
    ) as AdvancedDraft;
    const validTime = (value: string) =>
      /^\d+$/.test(value) && Number.isSafeInteger(Number(value));
    if (
      (values.from && !validTime(values.from)) ||
      (values.to && values.to !== "now" && !validTime(values.to))
    ) {
      setFilterError("时间须为非负整数毫秒时间戳；结束时间也可填写 now。");
      return;
    }
    const runRow = run.data?.items?.[0];
    const from = values.from ? Number(values.from) : numeric(runRow?.start_ms);
    const to =
      values.to === "now"
        ? Date.now()
        : values.to
          ? Number(values.to)
          : numeric(runRow?.end_ms);
    if (from !== null && to !== null && from > to) {
      setFilterError("开始时间不能晚于结束时间。");
      return;
    }
    if (!validTime(values.offset)) {
      setFilterError("跳过请求数须为非负整数。");
      return;
    }
    const next = new URLSearchParams(params);
    for (const key of advancedKeys) {
      if (values[key]) next.set(key, values[key]);
      else next.delete(key);
    }
    const changedScope = advancedKeys.some(
      (key) =>
        key !== "offset" &&
        values[key] !== (query[key] ?? (key === "page_size" ? "50" : "")),
    );
    if (changedScope && values.offset === (query.offset ?? "0"))
      next.set("offset", "0");
    setTraceSelection(null);
    setFilterError("");
    setParams(next);
  };
  const clearFilters = () => {
    const next = new URLSearchParams(params);
    for (const key of [
      "trial",
      "status",
      "from",
      "to",
      "session_id",
      "turn_id",
    ])
      next.delete(key);
    next.set("offset", "0");
    setDraft(advancedDraft(next));
    setFilterError("");
    setTraceSelection(null);
    setParams(next);
  };
  const hasFilters = [
    "trial",
    "status",
    "from",
    "to",
    "session_id",
    "turn_id",
  ].some((key) => query[key]);
  const total = numeric(page.data?.total) ?? 0;
  const rows = page.data?.items ?? [];
  const selectedOnPage = rows.some(
    (item) => item.turn_id === query.selected_turn,
  );
  const closeDetail = () => {
    returnFocus.current = query.selected_turn;
    change("selected_turn", "");
  };
  const detail =
    !detailUnavailable && query.selected_turn && page.data ? (
      <section
        ref={detailRegion}
        id={`request-detail-${encodeURIComponent(query.selected_turn)}`}
        className="request-detail"
        aria-label={`请求详情 ${query.selected_turn}`}
      >
        <Detail
          key={`${id}-${query.selected_turn}`}
          id={id}
          turn={query.selected_turn}
          params={params}
          update={change}
          settings={settings}
          qualityEnabled={
            run.data?.items?.[0]?.response_quality_enabled === true
          }
          trace={trace}
          changeTrace={(next) =>
            setTraceSelection(
              next ? { scope: params.toString(), trace: next } : null,
            )
          }
          onClose={closeDetail}
        />
      </section>
    ) : null;
  return (
    <div className="requests-page">
      <header className="request-page-heading">
        <div>
          <h1>请求与执行记录</h1>
          <p className="request-task-name">
            {run.data?.items?.[0] ? text(run.data.items[0].name) : id}
          </p>
        </div>
        <details className="run-task-actions request-object-actions">
          <summary>任务信息</summary>
          <div className="run-task-menu">
            <span className="identity">测试任务编号：{id}</span>
            <CopyButton key={id} value={id} label="复制任务编号" />
            <Link className="request-back-link" to={runListReturn(params)}>
              返回测试列表
            </Link>
            <Link
              className="request-back-link"
              to={`/runs/${encodeURIComponent(id)}?${params}`}
            >
              ← 返回工作台（保留筛选）
            </Link>
          </div>
        </details>
      </header>
      <TaskNavigation
        active="requests"
        hrefs={{
          scene: `/runs/${encodeURIComponent(id)}?${sceneScope}`,
          results: `/runs/${encodeURIComponent(id)}/results?${navigationScope}`,
          requests: `/runs/${encodeURIComponent(id)}/requests?${params}`,
          trace: `/runs/${encodeURIComponent(id)}/trace?${navigationScope}`,
          diagnostics: `/runs/${encodeURIComponent(id)}/diagnostics?${navigationScope}`,
        }}
      />
      <section className="request-filter-workspace" aria-label="请求筛选">
        <div className="toolbar request-primary-filters">
          <h2>筛选请求</h2>
          <label>
            测试轮次
            <select
              value={query.trial || ""}
              onChange={(e) => change("trial", e.target.value)}
            >
              <option value="">全部</option>
              {trials.data?.items?.map((r) => (
                <option key={text(r.trial_id)} value={text(r.trial_id)}>
                  {text(r.name)}
                </option>
              ))}
            </select>
          </label>
          <label>
            状态
            <select
              value={query.status || ""}
              onChange={(e) => change("status", e.target.value)}
            >
              <option value="">全部</option>
              {["succeeded", "failed", "cancelled"].map((s) => (
                <option key={s} value={s}>
                  {stateLabel(s)}
                </option>
              ))}
            </select>
          </label>
        </div>
        {hasFilters && (
          <section
            className="request-applied-scope"
            aria-label="已应用的请求范围"
          >
            <p>
              <strong>当前范围</strong>
              {" · "}
              {query.trial
                ? `轮次：${text(trials.data?.items?.find((trial) => trial.trial_id === query.trial)?.name ?? query.trial)}`
                : "全部轮次"}
              {" · "}
              {query.status ? stateLabel(query.status) : "全部状态"}
              {" · "}
              {query.from || "测试开始"} →{" "}
              {query.to === "now" ? "当前时间" : query.to || "测试结束"}
              {query.session_id && ` · 会话：${query.session_id}`}
              {query.turn_id && ` · 请求：${query.turn_id}`}
            </p>
            <button onClick={clearFilters}>清除筛选</button>
          </section>
        )}
        <details>
          <summary>
            时间、标识与列表位置（高级）
            {advancedFilterCount > 0 && ` · 已设置 ${advancedFilterCount} 项`}
          </summary>
          <form
            onSubmit={(event) => {
              event.preventDefault();
              applyAdvanced();
            }}
          >
            <div className="toolbar request-secondary-filters">
              <label>
                每页请求数
                <select
                  value={draft.page_size}
                  onChange={(e) => edit("page_size", e.target.value)}
                >
                  {[10, 25, 50, 100, 250, 1000].map((n) => (
                    <option key={n}>{n}</option>
                  ))}
                </select>
              </label>
              {(["from", "to"] as const).map((key) => (
                <label key={key}>
                  {key === "from" ? "开始时间" : "结束时间"}
                  <input
                    value={draft[key]}
                    onChange={(e) => edit(key, e.target.value)}
                    title={
                      key === "from"
                        ? "毫秒时间戳，留空使用测试开始时间"
                        : "毫秒时间戳或 now，留空使用测试结束时间"
                    }
                    placeholder={
                      key === "to"
                        ? "留空使用测试结束时间"
                        : "留空使用测试开始时间"
                    }
                  />
                </label>
              ))}

              {(["session_id", "turn_id"] as const).map((key) => (
                <label key={key}>
                  {fieldLabel(key)}
                  <input
                    value={draft[key]}
                    onChange={(e) => edit(key, e.target.value)}
                    placeholder="粘贴完整标识"
                  />
                </label>
              ))}
              <label>
                跳过前几条请求
                <input
                  type="number"
                  min="0"
                  value={draft.offset}
                  onChange={(e) => edit("offset", e.target.value)}
                />
              </label>
            </div>
            {filterError && (
              <p className="error" role="alert">
                {filterError}
              </p>
            )}
            <div className="toolbar request-filter-actions">
              <button type="submit" className="primary">
                应用高级筛选
              </button>
              <span className="muted">编辑后点击应用，列表才会更新。</span>
            </div>
          </form>
          <p className="muted">
            留空查看整个测试过程。手动填写时间时使用毫秒时间戳；结束时间可填
            now，表示当前时间。筛选时间不会截短请求本身的耗时。
          </p>
          <p className="muted">
            一个测试任务可以包含多个轮次。选择轮次后，可查看该组负载下的请求和重试记录。
          </p>
          <p className="muted">
            列表与总数同时读取；测试运行中，翻页可能看到新写入的记录。
            请求明细从测试结束起保留七天，点击“详情”查看每次执行与重试。
          </p>
        </details>
      </section>
      <ErrorMessage error={run.error} />
      <ErrorMessage error={trials.error} />
      <ErrorMessage error={page.error} />
      {detail && !selectedOnPage && (
        <section
          className="request-outside-page"
          aria-label="当前页外的所选请求"
        >
          <p className="notice">
            所选请求不在当前分页或筛选结果中；下方保留该请求的完整详情。
          </p>
          {detail}
        </section>
      )}
      {!detailUnavailable && (!trace || selectedOnPage) && (
        <Panel
          title="已记录的请求"
          aside={
            <div className="request-list-tools">
              <Updated time={page.dataUpdatedAt} stale={!!page.error} />
              <button ref={refreshButton} onClick={() => void page.refetch()}>
                刷新本页
              </button>
            </div>
          }
        >
          <table className="request-list" aria-label="请求">
            <thead hidden={!!trace}>
              <tr>
                <th scope="col">请求 / 测试轮次</th>
                <th scope="col">状态</th>
                {(["ttft", "tpot", "e2e"] as const).map((name) => (
                  <th scope="col" key={name} title={metricHelp(name)}>
                    {name.toUpperCase()}
                  </th>
                ))}
                <th scope="col">详情</th>
              </tr>
            </thead>
            {rows.map((row) => {
              const turnId = text(row.turn_id);
              const selected = turnId === query.selected_turn;
              const trialName =
                trials.data?.items?.find(
                  (trial) => trial.trial_id === row.trial_id,
                )?.name ?? row.trial_id;
              return (
                <tbody key={turnId} hidden={!!trace && !selected}>
                  <tr
                    className="request-summary-row"
                    data-testid="request-summary-row"
                    data-turn-id={turnId}
                    data-selected={selected || undefined}
                    hidden={!!trace}
                  >
                    <td className="request-identity-cell">
                      <strong>
                        {row.request == null || row.request === ""
                          ? turnId
                          : text(row.request)}
                      </strong>
                      <span className="request-trial">
                        {trialName == null || trialName === ""
                          ? "轮次未记录"
                          : text(trialName)}
                      </span>
                      <span className="identity" title={turnId}>
                        {turnId.length > 24
                          ? `${turnId.slice(0, 8)}…${turnId.slice(-8)}`
                          : turnId}
                      </span>
                    </td>
                    <td className="request-state-cell">
                      <State value={row.status} />
                    </td>
                    {(["ttft", "tpot", "e2e"] as const).map((name) => (
                      <td className="request-metric-cell" key={name}>
                        <RequestMetricValue row={row} name={name} />
                      </td>
                    ))}
                    <td className="request-action-cell">
                      <button
                        ref={(button) => {
                          if (button) triggers.current.set(turnId, button);
                          else triggers.current.delete(turnId);
                        }}
                        aria-label={`${selected ? "收起" : "展开"}请求详情 ${turnId}`}
                        aria-expanded={selected}
                        aria-controls={
                          selected
                            ? `request-detail-${encodeURIComponent(turnId)}`
                            : undefined
                        }
                        onClick={() => {
                          if (selected) closeDetail();
                          else change("selected_turn", turnId);
                        }}
                      >
                        {selected ? "收起" : "详情"}
                        <span aria-hidden="true">{selected ? " −" : " +"}</span>
                      </button>
                    </td>
                  </tr>
                  {selected && detail && (
                    <tr
                      className="request-detail-row"
                      data-testid="request-detail-row"
                      data-turn-id={turnId}
                    >
                      <td colSpan={6}>{detail}</td>
                    </tr>
                  )}
                </tbody>
              );
            })}
          </table>
          {!trace && !rows.length && (
            <p className="request-list-empty" role="status">
              {page.isPending
                ? "正在读取请求…"
                : page.error
                  ? "当前没有可显示的请求记录。"
                  : "当前分页没有符合条件的请求。"}
            </p>
          )}
          {!trace && !rows.length && !page.isPending && !page.error && (
            <div className="toolbar request-empty-actions">
              {offset > 0 && (
                <button onClick={() => change("offset", "0")}>
                  回到第一页
                </button>
              )}
              {hasFilters && (
                <button onClick={clearFilters}>清除条件并查看请求</button>
              )}
            </div>
          )}
          <nav aria-label="请求列表分页" hidden={!!trace}>
            <Pager
              offset={offset}
              size={size}
              total={total}
              onPage={(n) => change("offset", String(n))}
            />
          </nav>
        </Panel>
      )}
    </div>
  );
}
