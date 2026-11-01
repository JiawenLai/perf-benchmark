import { useEffect, useId, useRef, useState } from "react";
import { notify } from "./operation-feedback";

export default function CopyButton({
  value,
  label,
}: {
  value: string;
  label: string;
}) {
  const notificationId = useId();
  const generation = useRef(0);
  const inFlight = useRef(false);
  const [pending, setPending] = useState(false);
  useEffect(
    () => () => {
      generation.current += 1;
      notify.dismiss(notificationId);
    },
    [notificationId, value],
  );
  const [result, setResult] = useState<{
    value: string;
    status: "idle" | "pending" | "success" | "failed";
  }>({ value, status: "idle" });
  const status = result.value === value ? result.status : "idle";
  const copy = async () => {
    if (inFlight.current) return;
    inFlight.current = true;
    setPending(true);
    const sourceGeneration = generation.current;
    const id = notify.loading("正在复制…", {
      id: notificationId,
      description: label,
    });
    setResult({ value, status: "pending" });
    try {
      await navigator.clipboard.writeText(value);
      setResult({ value, status: "success" });
      if (generation.current === sourceGeneration)
        notify.success("已复制", { id, description: label });
    } catch {
      setResult({ value, status: "failed" });
      if (generation.current === sourceGeneration)
        notify.error("复制失败", {
          id,
          description: "请允许剪贴板访问，或手动选择编号。",
        });
    } finally {
      inFlight.current = false;
      setPending(false);
    }
  };
  return (
    <span className="copy-control">
      <button
        type="button"
        aria-label={label}
        aria-disabled={pending}
        aria-busy={pending}
        onClick={() => void copy()}
      >
        <span className="copy-button-label" aria-hidden="true">
          {label}
        </span>
        <span className="copy-button-progress" aria-hidden="true">
          正在复制…
        </span>
      </button>
      {status === "failed" && (
        <span role="alert" className="copy-feedback copy-failed">
          未能复制，请手动选择编号。
        </span>
      )}
    </span>
  );
}
