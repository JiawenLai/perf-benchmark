import { useId, useRef } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { api } from "./api";
import { notify } from "./operation-feedback";

export default function DeleteTask({
  id,
  name,
  blockedReason,
}: {
  id: string;
  name: string;
  blockedReason?: string;
}) {
  const client = useQueryClient();
  const navigate = useNavigate();
  const dialog = useRef<HTMLDialogElement>(null);
  const title = useId();
  const busy = useRef(false);
  const deletion = useMutation({
    retry: false,
    mutationFn: () =>
      api<{ state: string }>("/api/control/delete", undefined, { id }),
    onSuccess: ({ state }) => {
      const base = `/api/runs/${encodeURIComponent(id)}`;
      client.removeQueries({
        predicate: ({ queryKey: [group, key] }) =>
          group === "run-picker" ||
          group === "comparison-task-catalog" ||
          (group === "detail-unavailable" && key === base) ||
          (group === "api" &&
            (String(key).startsWith("/api/control/jobs?") ||
              String(key).startsWith("/api/runs?") ||
              key === base ||
              String(key).startsWith(base + "/"))),
      });
      notify.success("任务已删除", {
        description:
          state === "trash_pending" ? `${name} · 剩余文件将在后台清理。` : name,
      });
    },
    onSettled: () => {
      busy.current = false;
    },
  });

  return (
    <>
      <button
        type="button"
        className="task-delete-trigger"
        disabled={!!blockedReason}
        aria-describedby={blockedReason ? title : undefined}
        onClick={() => {
          deletion.reset();
          dialog.current?.showModal();
        }}
      >
        删除整个任务
      </button>
      {blockedReason && <small id={title}>{blockedReason}</small>}
      <dialog
        className="task-action-dialog"
        ref={dialog}
        aria-labelledby={title + "-dialog"}
        onCancel={(event) => {
          if (busy.current) event.preventDefault();
        }}
      >
        <h2 id={title + "-dialog"}>永久删除任务？</h2>
        <p>
          <strong>{name}</strong> · {id.replace(/^run-/, "").slice(0, 8)}
        </p>
        <p>将删除任务记录、永久汇总、请求明细、日志和报告。删除后无法恢复。</p>
        {deletion.error && (
          <p role="alert">删除失败：{deletion.error.message}</p>
        )}
        <div className="toolbar">
          <button
            type="button"
            autoFocus
            disabled={deletion.isPending}
            onClick={() => dialog.current?.close()}
          >
            保留任务
          </button>
          <button
            type="button"
            className="task-delete-submit"
            disabled={!!blockedReason || deletion.isPending}
            onClick={() => {
              if (busy.current || blockedReason) return;
              busy.current = true;
              deletion.mutate(undefined, {
                onSuccess: () => navigate("/runs", { replace: true }),
              });
            }}
          >
            {deletion.isPending ? "正在删除…" : "确认删除"}
          </button>
        </div>
      </dialog>
    </>
  );
}
