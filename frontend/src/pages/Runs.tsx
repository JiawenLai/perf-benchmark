import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { numeric, text, useRead, useRefresh, type Row } from "../api";
import { ErrorMessage, Pager, Panel, State, Updated } from "../components";
import { stateLabel } from "../labels";
import "../runs.css";
import { ClockIcon, TrayIcon } from "@phosphor-icons/react";

const ACTIVE_SIZE = 6;
const HISTORY_SIZE = 50;
const MAX_SELECTED = 4;
const pageNumber = (value: string | null) =>
  Math.max(1, Math.floor(Number(value)) || 1);
const shortId = (id: string) =>
  id.length > 20 ? `${id.slice(0, 12)}…${id.slice(-6)}` : id;
const started = (value: unknown) =>
  typeof value === "number" ? new Date(value).toLocaleString() : "未记录";
const count = (value: unknown) => numeric(value)?.toLocaleString() ?? "—";

export default function Runs() {
  const [params, setParams] = useSearchParams();
  const [selectedNames, setSelectedNames] = useState<Record<string, string>>(
    {},
  );
  const page = pageNumber(params.get("page"));
  const activePage = pageNumber(params.get("active_page"));
  const rawSelection = params.getAll("run").filter(Boolean);
  const selection = [...new Set(rawSelection)].slice(0, MAX_SELECTED);
  const activeQuery = new URLSearchParams({
    group: "active",
    page_size: String(ACTIVE_SIZE),
    page: String(activePage),
  });
  const historyQuery = new URLSearchParams({
    group: "history",
    page: String(page),
  });
  for (const key of ["search", "status"]) {
    const value = params.get(key);
    if (value) historyQuery.set(key, value);
  }
  const active = useRead("/api/runs?" + activeQuery);
  const history = useRead("/api/runs?" + historyQuery);
  useRefresh(true, "runs");
  const rows = [...(active.data?.items ?? []), ...(history.data?.items ?? [])];
  const duplicateIds = new Set([
    ...(active.data?.duplicate_run_ids ?? []),
    ...(history.data?.duplicate_run_ids ?? []),
  ]);
  const errors = [
    ...new Map(
      [...(active.data?.errors ?? []), ...(history.data?.errors ?? [])].map(
        (error) => [text(error.file), error],
      ),
    ).values(),
  ];
  const counts = active.data?.counts ?? history.data?.counts;
  const writeSelection = (ids: string[]) => {
    const next = new URLSearchParams(params);
    next.delete("run");
    ids.forEach((id) => next.append("run", id));
    setParams(next);
    setSelectedNames((names) =>
      Object.fromEntries(
        Object.entries(names).filter(([id]) => ids.includes(id)),
      ),
    );
  };
  const toggle = (row: Row) => {
    const id = text(row.id);
    const next = selection.includes(id)
      ? selection.filter((item) => item !== id)
      : [...selection, id];
    if (next.length > MAX_SELECTED || duplicateIds.has(id)) return;
    writeSelection(next);
    if (next.includes(id))
      setSelectedNames((names) => ({ ...names, [id]: text(row.name) }));
  };
  const update = (key: string, value: string, resetPage = false) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    if (resetPage) next.delete("page");
    setParams(next);
  };
  const checkbox = (row: Row) => {
    const id = text(row.id);
    return (
      <input
        type="checkbox"
        aria-label={`选择 ${text(row.name)} (${id})`}
        checked={selection.includes(id)}
        disabled={
          duplicateIds.has(id) ||
          (!selection.includes(id) && selection.length >= MAX_SELECTED)
        }
        onChange={() => toggle(row)}
      />
    );
  };
  const compare = new URLSearchParams({ runs: selection.join(",") });
  if (selection.length === 2) {
    compare.set("baseline", selection[0]);
    compare.set("candidate", selection[1]);
  }
  const selectionInvalid = rawSelection.length !== selection.length;
  const canCompare =
    selection.length >= 2 && !selection.some((id) => duplicateIds.has(id));
  return (
    <div className="run-center">
      <header className="page-head">
        <div>
          <h1>测试中心</h1>
          <p className="muted">
            跟踪运行中的测试，整理历史结果，选择测试进行对比。
          </p>
        </div>
        <div className="run-center-actions">
          <button
            onClick={() => {
              void active.refetch();
              void history.refetch();
            }}
          >
            刷新
          </button>
          <Link className="button primary" to="/control">
            启动测试
          </Link>
        </div>
      </header>
      <div className="run-center-summary" aria-label="测试数量">
        <span>
          <strong>{count(counts?.active)}</strong> 进行中
        </span>
        <span>
          <strong>{count(counts?.history)}</strong> 已结束
        </span>
        <span>
          <strong>{count(counts?.total)}</strong> 全部测试
        </span>
        <Updated
          time={Math.min(active.dataUpdatedAt, history.dataUpdatedAt)}
          stale={!!active.error || !!history.error}
        />
      </div>
      {!!errors.length && (
        <div className="notice">
          部分结果未读取：
          {errors
            .map((error) => `${text(error.file)}（${text(error.error)}）`)
            .join("、")}
        </div>
      )}
      {!!duplicateIds.size && (
        <div role="alert" className="notice error">
          发现重复的测试任务 ID，无法区分结果，已禁用这些测试的选择：
          {[...duplicateIds].join(", ")}
        </div>
      )}
      <Panel
        title="进行中的测试"
        aside={<span className="muted">每 5 秒检查 · 已保存状态</span>}
      >
        <ErrorMessage error={active.error} />
        <div className="active-runs">
          {active.data?.items?.map((row, index) => {
            const id = text(row.id);
            return (
              <article
                key={`${id}-${index}`}
                className={`active-run ${selection.includes(id) ? "is-selected" : ""}`}
              >
                <div className="active-run-heading">
                  <label>
                    {checkbox(row)}
                    <span>加入对比</span>
                  </label>
                  <State value={row.status} />
                </div>
                {duplicateIds.has(id) ? (
                  <strong>{text(row.name)}</strong>
                ) : (
                  <Link
                    className="run-name"
                    to={`/runs/${encodeURIComponent(id)}`}
                  >
                    {text(row.name)}
                  </Link>
                )}
                <div className="identity" title={id}>
                  {shortId(id)}
                </div>
                <div className="active-run-start">
                  <span>开始时间</span>
                  <time>{started(row.start_ms)}</time>
                </div>
                <p className="muted">最终请求计数将在测试收尾后汇总。</p>
                {!duplicateIds.has(id) && (
                  <Link
                    className="button"
                    to={`/runs/${encodeURIComponent(id)}`}
                  >
                    进入压测现场
                  </Link>
                )}
              </article>
            );
          })}
        </div>
        {!active.data?.items?.length && !active.error && (
          <div className="run-center-empty">
            <ClockIcon size={24} aria-hidden="true" />
            {active.isFetching
              ? "正在读取运行状态…"
              : activePage > 1
                ? "此页没有进行中的测试，请返回上一页。"
                : "当前没有进行中的测试。可启动新测试，或查看下方的历史结果。"}
          </div>
        )}
        {(active.data?.total ?? 0) > ACTIVE_SIZE || activePage > 1 ? (
          <Pager
            offset={(activePage - 1) * ACTIVE_SIZE}
            size={ACTIVE_SIZE}
            total={active.data?.total ?? 0}
            onPage={(offset) =>
              update("active_page", String(offset / ACTIVE_SIZE + 1))
            }
          />
        ) : null}
      </Panel>
      <Panel
        title="历史结果"
        aside={<span className="muted">汇总长期保留 · 请求明细保留七天</span>}
      >
        <div className="run-history-filters">
          <label>
            搜索
            <input
              value={params.get("search") ?? ""}
              placeholder="测试名称或任务 ID"
              onChange={(e) => update("search", e.target.value, true)}
            />
          </label>
          <label>
            状态
            <select
              value={params.get("status") ?? ""}
              onChange={(e) => update("status", e.target.value, true)}
            >
              <option value="">全部结束状态</option>
              {["succeeded", "failed", "cancelled"].map((status) => (
                <option key={status} value={status}>
                  {stateLabel(status)}
                </option>
              ))}
            </select>
          </label>
          {(params.get("search") || params.get("status")) && (
            <button
              type="button"
              onClick={() => {
                const next = new URLSearchParams(params);
                for (const key of ["search", "status", "page"])
                  next.delete(key);
                setParams(next);
              }}
            >
              清除筛选
            </button>
          )}
          <span className="muted">勾选 2 至 4 个测试进行对比</span>
        </div>
        <ErrorMessage error={history.error} />
        <div className="table-scroll">
          <table className="run-history-table" aria-label="历史测试记录">
            <thead>
              <tr>
                <th>对比</th>
                <th>测试 / 任务 ID</th>
                <th>状态</th>
                <th>开始时间</th>
                <th>
                  请求数 <small>成功 / 失败 / 取消</small>
                </th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {history.data?.items?.map((row, index) => {
                const id = text(row.id);
                return (
                  <tr
                    key={`${id}-${index}`}
                    className={
                      selection.includes(id) ? "is-selected" : undefined
                    }
                  >
                    <td>{checkbox(row)}</td>
                    <td>
                      {duplicateIds.has(id) ? (
                        <strong>{text(row.name)}</strong>
                      ) : (
                        <Link
                          className="run-name"
                          to={`/runs/${encodeURIComponent(id)}?panel=results`}
                        >
                          {text(row.name)}
                        </Link>
                      )}
                      <div className="identity" title={id}>
                        {shortId(id)}
                      </div>
                    </td>
                    <td>
                      <State value={row.status} />
                    </td>
                    <td className="run-start-time">{started(row.start_ms)}</td>
                    <td className="run-counts">
                      <span>{count(row.succeeded_turns)}</span> /{" "}
                      <span
                        className={
                          Number(row.failed_turns) > 0
                            ? "has-failures"
                            : undefined
                        }
                      >
                        {count(row.failed_turns)}
                      </span>{" "}
                      / <span>{count(row.cancelled_turns)}</span>
                    </td>
                    <td>
                      {!duplicateIds.has(id) && (
                        <Link
                          to={`/runs/${encodeURIComponent(id)}?panel=results`}
                        >
                          查看结果
                        </Link>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {!history.data?.items?.length && !history.error && (
          <div className="run-center-empty">
            <TrayIcon size={24} aria-hidden="true" />
            {history.isFetching
              ? "正在加载历史结果…"
              : "暂无符合条件的历史结果。可调整筛选条件或等待测试结束。"}
          </div>
        )}
        <Pager
          offset={(page - 1) * HISTORY_SIZE}
          size={HISTORY_SIZE}
          total={history.data?.total ?? 0}
          onPage={(offset) => update("page", String(offset / HISTORY_SIZE + 1))}
        />
      </Panel>
      {!!selection.length && (
        <section className="run-compare-tray" aria-label="已选测试">
          <div className="run-compare-title">
            <strong>
              已选 {selection.length} / {MAX_SELECTED}
            </strong>
            <span className="muted">首个测试作为默认基准</span>
          </div>
          <div className="run-compare-chips">
            {selection.map((id, index) => (
              <button
                key={id}
                title={`移除 ${id}`}
                aria-label={`移除 ${id}`}
                onClick={() =>
                  writeSelection(selection.filter((item) => item !== id))
                }
              >
                <span>
                  {index === 0 && <b>基准 · </b>}
                  {text(
                    rows.find((row) => row.id === id)?.name ??
                      selectedNames[id] ??
                      shortId(id),
                  )}
                  <small>{shortId(id)}</small>
                </span>
                <span aria-hidden="true">×</span>
              </button>
            ))}
          </div>
          <div className="run-compare-actions">
            <button onClick={() => writeSelection([])}>清空</button>
            {canCompare ? (
              <Link className="button primary" to={`/compare?${compare}`}>
                对比 {selection.length} 个测试
              </Link>
            ) : (
              <button className="primary" disabled>
                {selection.length < 2 ? "再选择一个测试" : "请移除重复 ID"}
              </button>
            )}
          </div>
        </section>
      )}
      {selectionInvalid && (
        <div role="status" className="notice">
          选择列表已去重，最多保留前 4 个测试。
        </div>
      )}
    </div>
  );
}
