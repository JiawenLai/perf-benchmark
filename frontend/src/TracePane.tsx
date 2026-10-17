import { useState } from "react";
import { Link } from "react-router-dom";
import {
  numeric,
  path,
  usePageCache,
  useRead,
  type Document,
  type Row,
} from "./api";
import { ErrorMessage, Pager } from "./components";
import { metricHelp, reasonLabel, stateLabel } from "./labels";
import "./trace-pane.css";

type Props = {
  id: string;
  params: URLSearchParams;
  onRequest: (turnId: string) => void;
  onStatus: (status: string) => void;
  onDiagnostic: (relative?: string) => void;
};

type TimelineDocument = Document & { coverage?: Row[] };
const REQUEST_PAGE_SIZE = 6;

const readable = (value: unknown, empty = "未记录") =>
  value == null || value === "" ? empty : String(value);

function duration(value: unknown, unit: unknown) {
  const n = numeric(value);
  return n === null
    ? "不可用"
    : `${new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 3 }).format(n)} ${readable(unit, "（单位未记录）")}`;
}

function RequestMetric({
  row,
  name,
  label,
  statistic = "value",
}: {
  row: Row;
  name: string;
  label: string;
  statistic?: string;
}) {
  const metric = Array.isArray(row.metrics)
    ? (row.metrics as Row[]).find(
        (item) => item.metric === name && item.statistic === statistic,
      )
    : undefined;
  // Cache usage is a request fact; the other values are persisted metrics.
  const cached = name === "cached_tokens";
  const value = cached ? row.cached_tokens : metric?.value;
  const unit = cached ? "tokens" : metric?.unit;
  const unavailable =
    (metric?.availability != null && metric.availability !== "available") ||
    numeric(value) === null;
  const reason = cached
    ? "服务未上报缓存用量"
    : metric?.reason != null
      ? reasonLabel(metric.reason)
      : name === "itl" && !metric
        ? "未记录单次统计"
        : "未记录可用测量";
  const source =
    metric?.source === "server_usage"
      ? "服务端用量"
      : readable(metric?.source, "来源未记录");
  return (
    <span className="trace-request-metric" data-metric={name}>
      <span title={metricHelp(name)}>{label}</span>
      <strong title={cached ? "服务端缓存用量" : source}>
        {unavailable
          ? "—"
          : unit === "tokens"
            ? new Intl.NumberFormat("zh-CN").format(Number(value))
            : duration(value, unit)}
      </strong>
      {unavailable && (
        <small title={readable(metric?.reason, reason)}>{reason}</small>
      )}
    </span>
  );
}

function RequestMeasurements({ row }: { row: Row }) {
  return (
    <span className="trace-request-measurements">
      <span className="trace-request-metrics">
        <RequestMetric row={row} name="ttft" label="TTFT" />
        <RequestMetric row={row} name="tpot" label="TPOT" />
        <RequestMetric row={row} name="itl" label="ITL Mean" statistic="am" />
        <RequestMetric row={row} name="e2e" label="E2E" />
      </span>
      <span className="trace-request-metrics trace-request-tokens">
        <RequestMetric row={row} name="input_tokens" label="输入 Token" />
        <RequestMetric row={row} name="output_tokens" label="输出 Token" />
        <RequestMetric row={row} name="cached_tokens" label="缓存 Token" />
      </span>
    </span>
  );
}

function Timeline({ items }: { items: Row[] }) {
  const starts = items
    .map((item) => numeric(item.start))
    .filter((n) => n !== null);
  const ends = items.map((item) => numeric(item.end)).filter((n) => n !== null);
  const begin = starts.length ? Math.min(...starts) : 0;
  const finish = ends.length ? Math.max(...ends) : begin;
  const span = finish - begin;
  return (
    <ol className="trace-intervals" aria-label="客户端终态区间">
      {items.map((item, i) => {
        const start = numeric(item.start);
        const end = numeric(item.end);
        const positioned =
          start !== null && end !== null && end > start && span > 0;
        return (
          <li key={`${readable(item.request)}-${readable(item.start)}-${i}`}>
            <div className="trace-interval-meta">
              <span>{readable(item.request)}</span>
              <strong>{duration(item.duration_ms, "ms")}</strong>
            </div>
            <div className="trace-interval-track" aria-hidden="true">
              {positioned && (
                <span
                  style={{
                    left: `${((start - begin) / span) * 100}%`,
                    width: `${((end - start) / span) * 100}%`,
                  }}
                />
              )}
            </div>
            <p>{readable(item.state, "区间状态未记录")}</p>
          </li>
        );
      })}
    </ol>
  );
}

export default function TracePane({
  id,
  params,
  onRequest,
  onStatus,
  onDiagnostic,
}: Props) {
  const selected = params.get("selected_turn") || "";
  const scope = {
    trial: params.get("trial") || undefined,
    from: params.get("from") || undefined,
    to: params.get("to") || undefined,
  };
  const requestScope = JSON.stringify([
    id,
    scope.trial,
    scope.from,
    scope.to,
    params.get("status"),
  ]);
  const [page, setPage] = useState({ scope: requestScope, offset: 0 });
  // Reset synchronously with the filters so a new scope never reads an old page.
  const offset = page.scope === requestScope ? page.offset : 0;
  if (page.scope !== requestScope) setPage({ scope: requestScope, offset: 0 });
  const requestPath = path(id, "requests", {
    ...scope,
    status: params.get("status") || undefined,
    offset,
    page_size: REQUEST_PAGE_SIZE,
  });
  const requests = useRead(requestPath);
  usePageCache(`/api/runs/${encodeURIComponent(id)}`, "requests", requestPath);
  const committedTotal = numeric(requests.data?.total);
  const timeline = useRead(
    selected
      ? path(id, "timeline", {
          ...scope,
          detail: 1,
          selected_turn: selected,
          timeline_page: params.get("timeline_page") || undefined,
        })
      : null,
  );
  const turn = useRead(
    selected ? path(id, "turn", { turn_id: selected }) : null,
  );
  // A failed refresh must never leave stale diagnostic evidence on screen.
  const error = requests.error || timeline.error || turn.error;
  const document = error
    ? undefined
    : (timeline.data as TimelineDocument | undefined);
  const coverage = document?.coverage ?? [];
  const summary = document?.summary?.[0];
  const state = selected ? (summary?.state ?? document?.state) : "select_turn";
  const items = document?.items ?? [];
  const visibleIntervals = items.slice(0, 80);
  const detail = error ? undefined : turn.data?.items?.[0];
  const selectedRequest = (requests.data?.items ?? []).find(
    (row) => row.turn_id === selected,
  );
  const traceUrl =
    typeof detail?.trace_url === "string" ? detail.trace_url : undefined;
  const detailUrl = coverage.find(
    (row) => typeof row.detail_url === "string",
  )?.detail_url;
  const pages = numeric(summary?.pages) ?? 1;
  const overflow = summary?.remaining_attempts === true || pages > 1;
  const traceMode = summary?.trace_mode;
  const sampleRate = numeric(summary?.sample_rate);
  const message =
    state === "select_turn"
      ? "选择一条请求，展开它的执行区间与采集证据。"
      : state === "trace_disabled"
        ? "本次测试未开启 Trace，正式请求指标仍可查看。"
        : state === "clock_not_observed"
          ? "未记录客户端时钟锚点，无法定位终态区间。"
          : !items.length && !coverage.length
            ? "当前请求没有可展示的已提交执行区间。"
            : null;

  return (
    <section className="trace-pane" aria-labelledby="trace-pane-heading">
      <header className="trace-pane-header">
        <div>
          <span className="trace-eyebrow">REQUEST EVIDENCE / 请求证据</span>
          <h2 id="trace-pane-heading">请求与执行证据</h2>
          <p>已提交的终态记录 · 客户端区间与 Trace 采集覆盖</p>
        </div>
        <button
          className="trace-diagnostic-button"
          onClick={() => onDiagnostic()}
        >
          监控与排查 <span aria-hidden="true">↗</span>
        </button>
      </header>
      <ErrorMessage error={error} />
      <div className="trace-pane-layout">
        <div className="trace-request-column">
          <div className="trace-column-heading">
            <h3>请求切片</h3>
            <span>
              {committedTotal === null
                ? "当前筛选 · 已提交条数未取得"
                : `当前筛选 · 已提交 ${committedTotal} 条`}
            </span>
            <span>按请求顺序 · 每页 {REQUEST_PAGE_SIZE} 条</span>
          </div>
          <div className="trace-request-tools">
            <label title="只筛选请求切片，不改变汇总指标和趋势。">
              请求状态
              <select
                value={params.get("status") || ""}
                onChange={(event) => onStatus(event.target.value)}
              >
                <option value="">全部状态</option>
                <option value="succeeded">已完成</option>
                <option value="failed">失败</option>
                <option value="cancelled">已取消</option>
              </select>
            </label>
            <Link to={`/runs/${encodeURIComponent(id)}/requests?${params}`}>
              完整请求列表 <span aria-hidden="true">↗</span>
            </Link>
          </div>
          {!error && requests.isPending && <p role="status">正在读取请求…</p>}
          {!error && requests.data && !requests.data.items?.length && (
            <p className="trace-empty">所选范围内还没有已提交的请求。</p>
          )}
          {!error && (
            <ol
              key={requestPath}
              className="trace-request-list"
              aria-label="请求切片"
            >
              {(requests.data?.items ?? []).map((row, i) => {
                const turnId =
                  typeof row.turn_id === "string" ? row.turn_id : "";
                return (
                  <li key={turnId || i}>
                    <button
                      className="trace-request-card"
                      aria-pressed={!!turnId && selected === turnId}
                      disabled={!turnId}
                      onClick={() => onRequest(turnId)}
                    >
                      <span className="trace-request-title">
                        <strong>
                          {readable(row.request, `请求 ${offset + i + 1}`)}
                        </strong>
                        <span
                          className={`trace-status trace-status-${readable(row.status, "unknown")}`}
                        >
                          {stateLabel(row.status)}
                        </span>
                      </span>
                      <span className="trace-request-bottom">
                        <span className="trace-source">
                          来源记录 {readable(row.source_record)}
                        </span>
                        <span className="trace-request-open" aria-hidden="true">
                          {selected === turnId ? "↳" : "→"}
                        </span>
                      </span>
                      <RequestMeasurements row={row} />
                    </button>
                  </li>
                );
              })}
            </ol>
          )}
          {!error && committedTotal !== null && (
            <nav className="trace-request-pagination" aria-label="请求切片分页">
              <Pager
                offset={offset}
                size={REQUEST_PAGE_SIZE}
                total={committedTotal}
                onPage={(next) =>
                  setPage({ scope: requestScope, offset: next })
                }
              />
            </nav>
          )}
        </div>
        <div className="trace-evidence-column">
          <div className="trace-column-heading">
            <h3>客户端终态区间</h3>
            <span className="trace-evidence-stamp">已提交事实</span>
          </div>
          {!error && selected && (
            <div
              className="trace-selected-request"
              role="group"
              aria-label="当前选择的请求"
            >
              <span>正在查看</span>
              <strong title={selected}>
                {readable(
                  detail?.request ?? selectedRequest?.request,
                  selected,
                )}
              </strong>
              {requests.data && !selectedRequest && (
                <small>当前分页不含此请求</small>
              )}
            </div>
          )}
          {!error && selected && detail && (
            <div className="trace-selected-metrics" aria-label="当前请求指标">
              <div className="trace-column-heading">
                <h3>本次请求指标</h3>
                <span>最终 Attempt · 已提交结果</span>
              </div>
              <RequestMeasurements
                row={{ ...detail, metrics: turn.data?.metrics }}
              />
              <Link to={`/runs/${encodeURIComponent(id)}/requests?${params}`}>
                查看完整请求详情 <span aria-hidden="true">↗</span>
              </Link>
            </div>
          )}
          {!error && selected && timeline.isPending ? (
            <p role="status">正在展开执行证据…</p>
          ) : !error && message ? (
            <div className="trace-empty trace-selection-empty">
              <span className="trace-paper-icon" aria-hidden="true">
                ⌁
              </span>
              <p>{message}</p>
              <small>
                {selected
                  ? "区间只在记录提交且启用相应采集后显示。"
                  : "选择请求后展开；翻页时保留当前证据。"}
              </small>
            </div>
          ) : null}
          {!error && selected && document && (
            <>
              {coverage.length > 0 && (
                <div className="trace-sampling-note">
                  <span>{readable(traceMode, "Trace 模式未记录")}</span>
                  {sampleRate !== null && (
                    <span>配置采样率 {duration(sampleRate * 100, "%")}</span>
                  )}
                  {summary?.trace_export === false && (
                    <span>Trace 导出已关闭</span>
                  )}
                </div>
              )}
              {items.length > 0 && <Timeline items={visibleIntervals} />}
              {items.length > visibleIntervals.length && (
                <div className="trace-overflow">
                  <p>
                    当前面板展示前 80 个客户端区间，完整区间请在诊断视图查看。
                  </p>
                  <button
                    onClick={() =>
                      onDiagnostic(
                        typeof detailUrl === "string" ? detailUrl : undefined,
                      )
                    }
                  >
                    查看完整区间
                  </button>
                </div>
              )}
              {coverage.length > 0 && (
                <div className="trace-coverage" aria-label="执行采集覆盖">
                  {coverage.map((row, i) => (
                    <article
                      key={`${readable(row.turn_id)}-${readable(row.attempt)}-${i}`}
                    >
                      <div className="trace-coverage-heading">
                        <strong>Attempt {readable(row.attempt)}</strong>
                        <span>{stateLabel(row.status)}</span>
                      </div>
                      <dl>
                        <div>
                          <dt>首输出等待</dt>
                          <dd>{duration(row.first_output_wait_ms, "ms")}</dd>
                        </div>
                        <div>
                          <dt>输出接收区间</dt>
                          <dd>{duration(row.output_receive_span_ms, "ms")}</dd>
                        </div>
                        <div>
                          <dt>输出事件覆盖</dt>
                          <dd>
                            {readable(row.captured_outputs)} /{" "}
                            {readable(row.total_outputs)}
                          </dd>
                        </div>
                      </dl>
                      <p className="trace-output-evidence">
                        {readable(row.output_evidence, "采集状态未记录")}
                      </p>
                      {row.truncated === true && (
                        <p className="trace-truncation">
                          输出细节已截断，事件覆盖不完整。
                        </p>
                      )}
                    </article>
                  ))}
                </div>
              )}
              {overflow && (
                <div className="trace-overflow">
                  <p>该请求的执行记录超过一页，当前切片不能代表全部执行。</p>
                  <button
                    onClick={() =>
                      onDiagnostic(
                        typeof detailUrl === "string" ? detailUrl : undefined,
                      )
                    }
                  >
                    查看完整执行记录与分页
                  </button>
                </div>
              )}
              {traceUrl && summary?.trace_export !== false && (
                <button
                  className="trace-open-link"
                  onClick={() => onDiagnostic(traceUrl)}
                >
                  查看请求 Trace <span aria-hidden="true">↗</span>
                </button>
              )}
              {(items.length > 0 || coverage.length > 0) && (
                <p className="trace-footnote">
                  区间来自客户端接收观测。输出事件不等同于 token；服务端与 GPU
                  诊断通过“监控与排查”查看。
                </p>
              )}
            </>
          )}
        </div>
      </div>
    </section>
  );
}
