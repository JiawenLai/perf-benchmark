import { useState } from "react";

export default function CopyButton({
  value,
  label,
}: {
  value: string;
  label: string;
}) {
  const [result, setResult] = useState<{
    value: string;
    status: "idle" | "pending" | "success" | "failed";
  }>({ value, status: "idle" });
  const status = result.value === value ? result.status : "idle";
  const copy = async () => {
    setResult({ value, status: "pending" });
    try {
      await navigator.clipboard.writeText(value);
      setResult({ value, status: "success" });
    } catch {
      setResult({ value, status: "failed" });
    }
  };
  return (
    <span className="copy-control">
      <button
        type="button"
        aria-label={label}
        disabled={status === "pending"}
        onClick={() => void copy()}
      >
        {status === "pending" ? "正在复制…" : label}
      </button>
      {status === "success" && (
        <span role="status" className="copy-feedback">
          已复制
        </span>
      )}
      {status === "failed" && (
        <span role="alert" className="copy-feedback copy-failed">
          未能复制，请手动选择编号。
        </span>
      )}
    </span>
  );
}
