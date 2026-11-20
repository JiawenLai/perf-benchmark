import { useEffect, useId, useRef, useState } from "react";
import { InfoIcon } from "@phosphor-icons/react";
import { State } from "./components";
import { taskLabel } from "./labels";
import "./task-status.css";

export function taskFailureReason(reason: unknown) {
  return typeof reason === "string" && reason.trim()
    ? reason
    : "未记录具体失败原因。";
}

function FailedStatus({ reason }: { reason: unknown }) {
  const id = useId();
  const container = useRef<HTMLSpanElement>(null);
  const [mode, setMode] = useState<"closed" | "preview" | "pinned">("closed");
  const open = mode !== "closed";
  useEffect(() => {
    if (!open) return;
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMode("closed");
    };
    const outside = (event: PointerEvent) => {
      if (!container.current?.contains(event.target as Node)) setMode("closed");
    };
    document.addEventListener("keydown", escape);
    document.addEventListener("pointerdown", outside);
    return () => {
      document.removeEventListener("keydown", escape);
      document.removeEventListener("pointerdown", outside);
    };
  }, [open]);
  return (
    <span
      className="task-failure"
      ref={container}
      onPointerEnter={(event) => {
        if (event.pointerType === "mouse")
          setMode((mode) => (mode === "pinned" ? mode : "preview"));
      }}
      onPointerLeave={() => {
        if (!container.current?.contains(document.activeElement))
          setMode((mode) => (mode === "preview" ? "closed" : mode));
      }}
    >
      <button
        type="button"
        className="task-failure-button"
        aria-label="失败，查看失败原因"
        aria-controls={id}
        aria-expanded={open}
        aria-describedby={open ? id : undefined}
        onFocus={() =>
          setMode((mode) => (mode === "pinned" ? mode : "preview"))
        }
        onBlur={() => setMode("closed")}
        onClick={() =>
          setMode((mode) => (mode === "pinned" ? "closed" : "pinned"))
        }
      >
        失败 <InfoIcon size={14} aria-hidden="true" />
      </button>
      <span
        id={id}
        role="tooltip"
        hidden={!open}
        className="task-failure-reason"
      >
        {taskFailureReason(reason)}
      </span>
    </span>
  );
}

export default function TaskStatus({
  value,
  reason,
}: {
  value: unknown;
  reason: unknown;
}) {
  return value === "failed" ? (
    <FailedStatus reason={reason} />
  ) : (
    <State value={value} label={taskLabel(value)} />
  );
}

export function TaskStatusFilter({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <label className="task-status-filter">
      <span>状态</span>
      <select value={value} onChange={(event) => onChange(event.target.value)}>
        <option value="">全部状态</option>
        {[
          "created",
          "starting",
          "preparing",
          "running",
          "stopping",
          "succeeded",
          "failed",
          "cancelled",
        ].map((status) => (
          <option key={status} value={status}>
            {taskLabel(status)}
          </option>
        ))}
      </select>
    </label>
  );
}
