import { useLayoutEffect, useRef } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ArrowClockwiseIcon, MagnifyingGlassIcon } from "@phosphor-icons/react";
import { numeric, terminal, text, useRead, useRefresh } from "../api";
import { ErrorMessage, Pager, Updated } from "../components";
import StopTask from "../StopTask";
import TaskStatus, { TaskStatusFilter } from "../TaskStatus";
import "../task-list.css";

const PAGE_SIZE = 50;
const pageNumber = (value: string | null) => {
  const number = Number(value);
  return Number.isFinite(number) ? Math.max(1, Math.floor(number) || 1) : 1;
};
const shortId = (id: string) =>
  id.length > 24 ? `${id.slice(0, 14)}…${id.slice(-6)}` : id;
const started = (value: unknown) =>
  typeof value === "number" && Number.isFinite(value)
    ? new Date(value).toLocaleString()
    : "未记录";
const count = (value: unknown) => numeric(value)?.toLocaleString() ?? "—";

export default function Runs({
  controlEnabled = false,
}: {
  controlEnabled?: boolean;
}) {
  const [params, setParams] = useSearchParams();
  const pendingParams = useRef(params);
  useLayoutEffect(() => {
    pendingParams.current = params;
  }, [params]);
  const page = pageNumber(params.get("page"));
  const query = new URLSearchParams({
    page: String(page),
    page_size: String(PAGE_SIZE),
  });
  for (const key of ["search", "status"]) {
    const value = params.get(key);
    if (value) query.set(key, value);
  }
  const result = useRead(`/api/runs?${query}`);
  useRefresh(true, "runs");
  const rows = result.data?.items ?? [];
  const duplicateIds = new Set(result.data?.duplicate_run_ids ?? []);
  const counts = result.data?.counts;
  const filtered = !!(params.get("search") || params.get("status"));
  const update = (key: string, value: string, resetPage = false) => {
    // Compose rapid edits while the router's transition is still pending.
    const next = new URLSearchParams(pendingParams.current);
    if (value) next.set(key, value);
    else next.delete(key);
    if (resetPage) next.delete("page");
    pendingParams.current = next;
    setParams(next, { replace: key === "search" });
  };
  const clearFilters = () => {
    const next = new URLSearchParams(pendingParams.current);
    for (const key of ["search", "status", "page"]) next.delete(key);
    pendingParams.current = next;
    setParams(next);
  };

  return (
    <div className="task-list">
      {!!result.data?.errors?.length && (
        <div className="notice">
          部分结果未读取：
          {result.data.errors
            .map((error) => `${text(error.file)}（${text(error.error)}）`)
            .join("、")}
        </div>
      )}
      {!!duplicateIds.size && (
        <div role="alert" className="notice error">
          发现重复的测试任务 ID，无法区分结果，已禁用这些任务的打开：
          {[...duplicateIds].join(", ")}
        </div>
      )}
      <section className="task-list-body" aria-label="任务列表">
        <div className="task-list-toolbar">
          <label className="task-search cobalt-search">
            <MagnifyingGlassIcon size={16} aria-hidden="true" />
            <input
              aria-label="搜索任务"
              value={params.get("search") ?? ""}
              placeholder="任务名称或 ID"
              onChange={(event) => update("search", event.target.value, true)}
            />
          </label>
          <TaskStatusFilter
            value={params.get("status") ?? ""}
            onChange={(status) => update("status", status, true)}
          />
          {filtered && <button onClick={clearFilters}>清除筛选</button>}
          <button
            className="task-refresh"
            aria-busy={result.isFetching}
            disabled={result.isFetching}
            onClick={() => void result.refetch()}
          >
            <ArrowClockwiseIcon size={16} aria-hidden="true" /> 刷新
          </button>
        </div>
        <div className="task-list-meta">
          <div className="task-list-summary" aria-label="测试数量">
            <span>
              <strong>{count(counts?.total)}</strong> 全部任务
            </span>
            <span>
              <strong>{count(counts?.active)}</strong> 进行中
            </span>
            <span>
              <strong>{count(counts?.history)}</strong> 已结束
            </span>
            <Updated time={result.dataUpdatedAt} stale={!!result.error} />
          </div>
          <span>{count(result.data?.total)} 个任务</span>
        </div>
        <ErrorMessage error={result.error} />
        <div className="table-scroll">
          <table className="task-table" aria-label="测试任务列表">
            <thead>
              <tr>
                <th>任务名称</th>
                <th>状态</th>
                <th>开始时间</th>
                <th>成功请求</th>
                <th>失败请求</th>
                <th>取消请求</th>
                {controlEnabled && <th>操作</th>}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, index) => {
                const id = text(row.id);
                const ended = terminal(row.status);
                const ambiguous = duplicateIds.has(id);
                return (
                  <tr key={`${id}-${index}`}>
                    <td className="task-identity">
                      {ambiguous ? (
                        <strong>{text(row.name)}</strong>
                      ) : (
                        <Link
                          className="task-name"
                          to={`/runs/${encodeURIComponent(id)}${ended ? "/results" : ""}`}
                        >
                          {text(row.name)}
                        </Link>
                      )}
                      <span title={id}>{shortId(id)}</span>
                    </td>
                    <td>
                      <TaskStatus
                        value={row.status}
                        reason={row.failure_reason}
                      />
                      {row.partial_turn_counts === true && (
                        <small
                          className="task-partial"
                          title="仅统计停止前已写入的请求，未完成汇总"
                        >
                          部分结果
                        </small>
                      )}
                    </td>
                    <td className="task-start-time">{started(row.start_ms)}</td>
                    {["succeeded_turns", "failed_turns", "cancelled_turns"].map(
                      (key) => (
                        <td
                          key={key}
                          className="task-number"
                          title={
                            !ended
                              ? "最终请求计数将在任务结束后汇总"
                              : undefined
                          }
                        >
                          {ended ? count(row[key]) : "—"}
                        </td>
                      ),
                    )}
                    {controlEnabled && (
                      <td>
                        {!ambiguous &&
                          row.managed_task === true &&
                          row.process_state === "running" && (
                            <StopTask id={id} name={text(row.name)} />
                          )}
                      </td>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {!rows.length && !result.error && (
          <div
            className="task-list-empty"
            role="status"
            aria-label={
              result.isFetching
                ? "正在读取任务"
                : filtered
                  ? "筛选无结果"
                  : page > 1
                    ? "本页无任务"
                    : "暂无测试任务"
            }
          >
            <p>
              {result.isFetching
                ? "正在读取测试任务…"
                : filtered
                  ? "暂无符合条件的任务，可调整筛选条件。"
                  : page > 1
                    ? "本页暂无任务，可返回第一页查看。"
                    : result.data?.errors?.length
                      ? "未读取到可展示的任务，请处理读取错误后重试。"
                      : "还没有测试任务。返回首页，进入“开始测试”选择场景并启动测试。"}
            </p>
            {!result.isFetching && !filtered && page > 1 && (
              <button onClick={clearFilters}>返回第一页</button>
            )}
          </div>
        )}
        <footer className="task-list-footer">
          <span>汇总长期保留，请求明细保留七天。</span>
          <Pager
            offset={(page - 1) * PAGE_SIZE}
            size={PAGE_SIZE}
            total={result.data?.total ?? 0}
            onPage={(offset) => update("page", String(offset / PAGE_SIZE + 1))}
          />
        </footer>
      </section>
    </div>
  );
}
