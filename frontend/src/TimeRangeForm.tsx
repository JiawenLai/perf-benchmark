import { useState, type ReactNode } from "react";

export default function TimeRangeForm({
  from = "",
  to = "",
  defaultFrom,
  defaultTo,
  onApply,
  onReset,
  children,
}: {
  from?: string;
  to?: string;
  defaultFrom?: number | null;
  defaultTo?: number | null;
  onApply: (from: string, to: string) => void;
  onReset: () => void;
  children: ReactNode;
}) {
  const [draft, setDraft] = useState({ from, to });
  const [error, setError] = useState("");
  const changed = draft.from !== from || draft.to !== to;
  return (
    <form
      className="toolbar"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        const startText = draft.from.trim();
        const endText = draft.to.trim();
        if (
          (startText && !/^-?[0-9]+$/.test(startText)) ||
          (endText && endText !== "now" && !/^-?[0-9]+$/.test(endText))
        ) {
          setError("请输入整数毫秒时间戳；结束时间也可填写 now。");
          return;
        }
        if (
          [startText, endText].some(
            (value) =>
              value &&
              value !== "now" &&
              (Number(value) < 0 || Number(value) > 10 ** 15),
          )
        ) {
          setError("时间戳必须在 0 到 1000000000000000 之间。");
          return;
        }
        const start = startText ? Number(startText) : defaultFrom;
        const end =
          endText === "now"
            ? Date.now()
            : endText
              ? Number(endText)
              : (defaultTo ?? Date.now());
        if (start == null) {
          setError("正在读取测试开始时间，请稍后应用。");
          return;
        }
        if (start > end) {
          setError("开始时间不能晚于结束时间。");
          return;
        }
        setError("");
        onApply(startText, endText);
      }}
    >
      {children}
      <label>
        开始时间
        <input
          value={draft.from}
          inputMode="numeric"
          onChange={(event) => {
            setError("");
            setDraft((value) => ({ ...value, from: event.target.value }));
          }}
          placeholder="留空使用测试开始时间"
          title="毫秒时间戳，留空查看测试开始时间"
        />
      </label>
      <label>
        结束时间
        <input
          value={draft.to}
          onChange={(event) => {
            setError("");
            setDraft((value) => ({ ...value, to: event.target.value }));
          }}
          placeholder="留空使用测试结束时间"
          title="毫秒时间戳或 now，留空查看测试结束时间"
        />
      </label>
      <button type="submit" disabled={!changed}>
        应用时段
      </button>
      <button
        type="button"
        onClick={() => {
          setError("");
          setDraft({ from: "", to: "" });
          onReset();
        }}
      >
        查看整个测试过程
      </button>
      {changed && (
        <span className="muted" role="status">
          时段尚未应用
        </span>
      )}
      {error && <p role="alert">{error}</p>}
    </form>
  );
}
