import { taskLabel } from "./labels";
import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, text, type Document, type Row } from "./api";
import { ErrorMessage, Pager, State } from "./components";
import "./run-picker.css";

export function shortRunId(id: string) {
  return id.length > 20 ? `${id.slice(0, 8)}…${id.slice(-8)}` : id;
}

type Props = {
  selectedIds?: string[];
  onSelect: (row: Row) => void;
  onClose?: () => void;
};

/** Mount only while a chooser is visible. Directory reads do not join Run polling. */
export default function RunPicker({
  selectedIds = [],
  onSelect,
  onClose,
}: Props) {
  const input = useRef<HTMLInputElement>(null);
  const [draft, setDraft] = useState("");
  const [filter, setFilter] = useState({ search: "", page: 1 });
  useEffect(() => {
    input.current?.focus();
  }, []);
  useEffect(() => {
    const timer = setTimeout(() => {
      setFilter((previous) =>
        previous.search === draft.trim()
          ? previous
          : { search: draft.trim(), page: 1 },
      );
    }, 200);
    return () => clearTimeout(timer);
  }, [draft]);
  const query = new URLSearchParams({ page: String(filter.page) });
  if (filter.search) query.set("search", filter.search);
  const result = useQuery({
    queryKey: ["run-picker", query.toString()],
    queryFn: ({ signal }) => api<Document>(`/api/runs?${query}`, signal),
    staleTime: 0,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  });
  const pendingSearch = draft.trim() !== filter.search;
  const duplicateIds = new Set(result.data?.duplicate_run_ids ?? []);
  return (
    <div
      className="run-picker"
      onKeyDown={(event) => {
        if (event.key === "Escape" && onClose) {
          event.preventDefault();
          event.stopPropagation();
          onClose();
        }
        if (!["ArrowDown", "ArrowUp"].includes(event.key)) return;
        const choices = Array.from(
          event.currentTarget.querySelectorAll<HTMLButtonElement>(
            "[data-run-choice]:not(:disabled)",
          ),
        );
        const current = choices.indexOf(event.target as HTMLButtonElement);
        if (event.target !== input.current && current < 0) return;
        event.preventDefault();
        const next = event.key === "ArrowDown" ? current + 1 : current - 1;
        if (next < 0) input.current?.focus();
        else choices[Math.min(next, choices.length - 1)]?.focus();
      }}
    >
      <label className="run-picker-search">
        <span>查找测试任务</span>
        <input
          ref={input}
          type="search"
          value={draft}
          placeholder="搜索测试名称或 Run ID"
          onChange={(event) => setDraft(event.target.value)}
        />
      </label>
      <ErrorMessage error={result.error} />
      {result.error && (
        <button onClick={() => void result.refetch()}>重新加载</button>
      )}
      {!!result.data?.errors?.length && (
        <div className="notice">部分测试记录未能读取。</div>
      )}
      {!!result.data?.duplicate_run_ids?.length && (
        <div className="notice error" role="alert">
          存在重复的任务 ID，冲突记录已禁用，请先检查结果目录。
        </div>
      )}
      <div
        className="run-picker-list"
        aria-busy={result.isFetching || pendingSearch}
      >
        {!pendingSearch && !!result.data?.items?.length && (
          <ul aria-label="可选测试任务">
            {result.data.items.map((row, index) => {
              const id = text(row.id);
              const selected = selectedIds.includes(id);
              const duplicate = duplicateIds.has(id);
              return (
                <li key={`${id}-${index}`}>
                  <button
                    type="button"
                    data-run-choice
                    aria-pressed={selected}
                    disabled={selected || duplicate}
                    onClick={() => onSelect(row)}
                  >
                    <span className="run-picker-identity">
                      <strong>{text(row.name)}</strong>
                      <span title={id}>{shortRunId(id)}</span>
                    </span>
                    <span className="run-picker-state">
                      <State value={row.status} label={taskLabel(row.status)} />
                      {duplicate ? (
                        <small>ID 冲突</small>
                      ) : (
                        selected && <small>已选择</small>
                      )}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        )}
        {(pendingSearch || result.isPending) && (
          <p className="run-picker-empty" role="status">
            正在查找测试…
          </p>
        )}
        {!pendingSearch &&
          !result.isPending &&
          !result.error &&
          !result.data?.items?.length && (
            <p className="run-picker-empty" role="status">
              没有匹配的测试，请调整名称或 ID。
            </p>
          )}
      </div>
      {!pendingSearch && (
        <Pager
          offset={(filter.page - 1) * 50}
          size={50}
          total={result.data?.total ?? 0}
          onPage={(offset) =>
            setFilter((previous) => ({ ...previous, page: offset / 50 + 1 }))
          }
        />
      )}
    </div>
  );
}
