import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  ArrowClockwiseIcon,
  CaretDownIcon,
  DownloadSimpleIcon,
  InfoIcon,
} from "@phosphor-icons/react";
import type { Row } from "./api";
import CopyButton from "./CopyButton";
import "./task-info.css";

export function TaskRefresh({ onRefresh }: { onRefresh: () => void }) {
  return (
    <button
      type="button"
      className="task-refresh"
      onClick={onRefresh}
      title="刷新当前视图"
    >
      <ArrowClockwiseIcon size={16} aria-hidden="true" />
      刷新
    </button>
  );
}

export default function TaskInfo({
  id,
  task,
  children,
}: {
  id: string;
  task?: Row;
  children?: ReactNode;
}) {
  const disclosure = useRef<HTMLDetailsElement>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    const closeOutside = (event: PointerEvent) => {
      const details = disclosure.current;
      if (
        details &&
        event.target instanceof Node &&
        !details.contains(event.target) &&
        !details.querySelector("dialog[open]")
      ) {
        details.open = false;
      }
    };
    document.addEventListener("pointerdown", closeOutside);
    return () => document.removeEventListener("pointerdown", closeOutside);
  }, [open]);
  const artifact = `api/runs/${encodeURIComponent(id)}`;
  const hasLog = task?.managed_task === true && task.log_available === true;
  const hasReport = task?.report_available === true;
  return (
    <details
      className="run-task-actions"
      ref={disclosure}
      onToggle={(event) => setOpen(event.currentTarget.open)}
      onKeyDown={(event) => {
        const detail = event.currentTarget;
        if (
          event.key !== "Escape" ||
          !detail.open ||
          detail.querySelector("dialog[open]")
        )
          return;
        event.preventDefault();
        detail.open = false;
        detail.querySelector("summary")?.focus();
      }}
    >
      <summary>
        <InfoIcon size={16} aria-hidden="true" />
        <span>任务信息</span>
        <CaretDownIcon
          size={12}
          className="task-info-caret"
          aria-hidden="true"
        />
      </summary>
      <section className="run-task-menu" aria-label="任务信息">
        <div className="task-info-identity">
          <span>任务编号</span>
          <code title={id}>{id}</code>
          <CopyButton key={id} value={id} label="复制任务编号" />
        </div>
        {(hasLog || hasReport) && (
          <div className="task-info-artifacts">
            {hasLog && (
              <a href={`${artifact}/task.log`} download>
                <DownloadSimpleIcon size={16} aria-hidden="true" /> 下载诊断日志
              </a>
            )}
            {hasReport && (
              <a href={`${artifact}/report.html`} download>
                <DownloadSimpleIcon size={16} aria-hidden="true" /> 下载 HTML
                报告
              </a>
            )}
          </div>
        )}
        {children && <div className="task-info-management">{children}</div>}
      </section>
    </details>
  );
}
