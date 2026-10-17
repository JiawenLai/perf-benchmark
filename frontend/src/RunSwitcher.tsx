import { useEffect, useId, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { text } from "./api";
import RunPicker, { shortRunId } from "./RunPicker";
import "./run-switcher.css";

const HISTORY_KEY = "workbench.run-views";
type Visit = { id: string; query: string };

function readVisits(): Visit[] {
  try {
    const value: unknown = JSON.parse(
      sessionStorage.getItem(HISTORY_KEY) || "[]",
    );
    if (!Array.isArray(value)) return [];
    return value
      .filter(
        (entry): entry is Visit =>
          entry !== null &&
          typeof entry === "object" &&
          typeof entry.id === "string" &&
          typeof entry.query === "string",
      )
      .slice(-20);
  } catch {
    return [];
  }
}

export default function RunSwitcher({
  id,
  name,
}: {
  id: string;
  name?: string;
}) {
  const location = useLocation();
  const navigate = useNavigate();
  const [visits, setVisits] = useState(readVisits);
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const container = useRef<HTMLDivElement>(null);
  const dialogId = useId();
  useEffect(() => {
    // A directly opened URL always replaces the saved view for this Run.
    setVisits((previous) => {
      const next = [
        ...previous.filter((visit) => visit.id !== id),
        { id, query: location.search },
      ].slice(-20);
      try {
        sessionStorage.setItem(HISTORY_KEY, JSON.stringify(next));
      } catch {
        // Navigation still works when browser storage is disabled or full.
      }
      return next;
    });
  }, [id, location.search]);
  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => {
      if (!container.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [open]);
  const close = () => {
    setOpen(false);
    trigger.current?.focus();
  };
  return (
    <div
      className="run-switcher"
      ref={container}
      onKeyDown={(event) => {
        if (event.key === "Escape" && open) {
          event.preventDefault();
          close();
        }
      }}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
    >
      <button
        ref={trigger}
        type="button"
        className="run-switcher-trigger"
        aria-label="切换测试任务"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? dialogId : undefined}
        title={`${name || id} · ${id}`}
        onClick={() => setOpen((previous) => !previous)}
      >
        <span>切换任务</span>
        <strong>{name || shortRunId(id)}</strong>
        <span aria-hidden="true">⌄</span>
      </button>
      {open && (
        <div
          id={dialogId}
          className="run-switcher-popover"
          role="dialog"
          aria-label="切换测试任务"
        >
          <div className="run-switcher-heading">
            <span>切换后保留各任务的查看位置</span>
            <button type="button" onClick={close} aria-label="关闭任务切换器">
              ×
            </button>
          </div>
          <RunPicker
            selectedIds={[id]}
            onClose={close}
            onSelect={(row) => {
              const target = text(row.id);
              const query = visits.find((visit) => visit.id === target)?.query;
              close();
              navigate({
                pathname: `/runs/${encodeURIComponent(target)}`,
                search: query || "",
              });
            }}
          />
        </div>
      )}
    </div>
  );
}
