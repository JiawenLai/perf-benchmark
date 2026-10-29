import { useId, useState } from "react";
import { metricHelp, metricLabel } from "./labels";

export default function MetricPicker({
  value,
  options,
  onChange,
  label = "指标",
  ariaLabel,
  missing = "未记录",
}: {
  value: string;
  options: string[];
  onChange: (value: string) => void;
  label?: string;
  ariaLabel?: string;
  missing?: string;
}) {
  const id = useId();
  const [query, setQuery] = useState("");
  const needle = query.trim().toLocaleLowerCase();
  const matches = options.filter((key) =>
    `${key} ${metricLabel(key)}`.toLocaleLowerCase().includes(needle),
  );
  return (
    <div className="metric-picker">
      <label htmlFor={id}>{label}</label>
      {options.length > 12 && (
        <div className="metric-picker-search">
          <input
            type="search"
            aria-label={`搜索${ariaLabel || label}`}
            placeholder="搜索中文名称或 TTFT 等标识符"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
          {query && (
            <button type="button" onClick={() => setQuery("")}>
              清除搜索
            </button>
          )}
        </div>
      )}
      <select
        id={id}
        aria-label={ariaLabel}
        value={value}
        disabled={!options.length}
        title={metricHelp(value)}
        onChange={(event) => {
          onChange(event.target.value);
          setQuery("");
        }}
      >
        {!matches.includes(value) && (
          <option value={value}>
            {metricLabel(value)}（
            {options.includes(value) ? "当前选择" : missing}）
          </option>
        )}
        {matches.map((key) => (
          <option key={key} value={key}>
            {metricLabel(key)}
          </option>
        ))}
      </select>
      {needle && (
        <span className="muted metric-picker-count" role="status">
          {matches.length
            ? `找到 ${matches.length} 个指标`
            : "没有匹配项，保留当前选择"}
        </span>
      )}
    </div>
  );
}
