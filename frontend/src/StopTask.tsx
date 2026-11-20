import { useId, useRef } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "./api";
import { notify } from "./operation-feedback";

export default function StopTask({ id, name }: { id: string; name: string }) {
  const client = useQueryClient();
  const dialog = useRef<HTMLDialogElement>(null);
  const title = useId();
  const busy = useRef(false);
  const stop = useMutation({
    mutationFn: () => api("/api/control/cancel", undefined, { id }),
    retry: false,
    onSuccess: () => {
      dialog.current?.close();
      notify.success("任务已停止", { description: name });
    },
    onSettled: () => {
      busy.current = false;
      void client.invalidateQueries({
        predicate: ({ queryKey: [group, path] }) =>
          group === "run-picker" ||
          (group === "api" &&
            (String(path).startsWith("/api/runs") ||
              String(path).startsWith("/api/control/jobs"))),
      });
    },
  });
  return (
    <>
      <button
        type="button"
        onClick={() => {
          stop.reset();
          dialog.current?.showModal();
        }}
      >
        停止
      </button>
      <dialog
        className="task-action-dialog"
        ref={dialog}
        aria-labelledby={title}
        onCancel={(event) => {
          if (busy.current) event.preventDefault();
        }}
      >
        <h2 id={title}>停止测试任务？</h2>
        <p>{name}</p>
        <p>停止后保留已写入的结果和日志。</p>
        {stop.error && <p role="alert">{stop.error.message}</p>}
        <div className="toolbar">
          <button
            type="button"
            autoFocus
            disabled={stop.isPending}
            onClick={() => dialog.current?.close()}
          >
            继续运行
          </button>
          <button
            type="button"
            disabled={stop.isPending}
            onClick={() => {
              if (!busy.current) {
                busy.current = true;
                stop.mutate();
              }
            }}
          >
            {stop.isPending ? "正在停止…" : "确认停止"}
          </button>
        </div>
      </dialog>
    </>
  );
}
