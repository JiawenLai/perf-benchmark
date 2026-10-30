import { useState, type ReactNode } from "react";
import type { Row } from "./api";
import { CaretRightIcon } from "@phosphor-icons/react";
import { formatResultNumber, missingReason } from "./result-dashboard-model";
import "./result-summary.css";
import { metricOptions, metricDisplay } from "./metric-options";
import "./metric-explorer.css";

const METRICS = [
  ["workload_rps", "value", "请求吞吐"],
  ["e2e", "p99", "E2E · P99"],
  ["ttft", "p99", "TTFT · P99"],
  ["tpot", "p99", "TPOT · P99"],
] as const;

export default function ResultSummary({
  rows,
  scopeId,
  scope,
  controls,
  onTrial,
  columns,
  onColumns,
}: {
  rows: Row[];
  scopeId: string;
  scope: "run" | "trial";
  controls: ReactNode;
  onTrial: (id: string) => void;
  columns?: string[];
  onColumns?: (columns: string[]) => void;
}) {
  const [search, setSearch] = useState("");
  const options = metricOptions(rows);
  const selected =
    columns ?? METRICS.map(([metric, statistic]) => `${metric}:${statistic}`);
  const metrics = selected.map((key) => {
    const [metric, statistic] = key.split(":");
    const preset = METRICS.find(([m, s]) => m === metric && s === statistic);
    return [
      metric,
      statistic,
      preset?.[2] ?? options.find((o) => o.key === key)?.label ?? key,
    ];
  });
  const trials = [
    ...new Map(
      rows
        .filter((row) => row.scope === "trial")
        .map((row) => [String(row.scope_id), String(row.name ?? row.scope_id)]),
    ).entries(),
  ];
  const perTrial =
    scope === "run" &&
    !rows.some((row) => row.scope === "run" && row.scope_id === scopeId) &&
    trials.length > 0;
  return (
    <section className="result-summary" aria-label="关键结果">
      <header>
        <div>
          <h2>关键结果</h2>
          <p>已保存的正式统计，曲线框选不会改变这些数值。</p>
        </div>
        <div className="result-summary-controls">{controls}</div>
      </header>
      {onColumns && (
        <details className="metric-column-editor">
          <summary>显示指标（{selected.length}）</summary>
          <label>
            搜索指标
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="名称或指标 ID"
            />
          </label>
          <div className="metric-column-options">
            {[...new Set([...selected, ...options.map((o) => o.key)])]
              .filter((key) =>
                `${options.find((o) => o.key === key)?.label ?? ""} ${key}`
                  .toLowerCase()
                  .includes(search.toLowerCase()),
              )
              .map((key) => (
                <label key={key}>
                  <input
                    type="checkbox"
                    checked={selected.includes(key)}
                    disabled={selected.includes(key) && selected.length === 1}
                    onChange={(e) =>
                      onColumns(
                        e.target.checked
                          ? [...selected, key]
                          : selected.filter((k) => k !== key),
                      )
                    }
                  />
                  {options.find((o) => o.key === key)?.label ??
                    `${key}（当前未记录）`}
                </label>
              ))}
          </div>
          <button
            onClick={() => onColumns(METRICS.map(([m, s]) => `${m}:${s}`))}
          >
            恢复默认指标
          </button>
        </details>
      )}
      {perTrial ? (
        <div className="table-scroll result-summary-trials">
          <table>
            <caption>按轮次查看已保存的统计，不合并不同负载。</caption>
            <thead>
              <tr>
                <th scope="col">测试轮次</th>
                {metrics.map(([, , label]) => (
                  <th scope="col" key={label}>
                    {label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {trials.map(([id, name]) => (
                <tr key={id}>
                  <th scope="row">
                    <button
                      className="result-summary-trial"
                      type="button"
                      onClick={() => onTrial(id)}
                      aria-label={`查看 ${name} 的指标`}
                    >
                      {name}
                      <CaretRightIcon size={14} aria-hidden="true" />
                    </button>
                  </th>
                  {metrics.map(([metric, statistic, label]) => {
                    const row = rows.find(
                      (row) =>
                        row.scope === "trial" &&
                        row.scope_id === id &&
                        row.metric === metric &&
                        row.statistic === statistic,
                    );
                    const { value, unit } = metricDisplay(row);
                    return (
                      <td
                        key={`${metric}:${statistic}`}
                        data-label={label}
                        title={
                          value === null
                            ? missingReason(row)
                            : `精确值：${row?.value_text ?? row?.value} ${row?.unit}`
                        }
                      >
                        {value === null ? (
                          <span className="muted">
                            不可用 · {missingReason(row)}
                          </span>
                        ) : (
                          <>
                            <strong>{formatResultNumber(value)}</strong>{" "}
                            <span className="muted">{unit}</span>
                          </>
                        )}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <dl className="result-summary-values">
          {metrics.map(([metric, statistic, label]) => {
            const row = rows.find(
              (row) =>
                row.scope === scope &&
                row.scope_id === scopeId &&
                row.metric === metric &&
                row.statistic === statistic,
            );
            const { value, unit } = metricDisplay(row);
            return (
              <div key={`${metric}:${statistic}`}>
                <dt>{label}</dt>
                <dd>
                  <strong>
                    {value === null ? "不可用" : formatResultNumber(value)}
                  </strong>
                  {value !== null && <span>{unit}</span>}
                </dd>
                {value === null && <p>{missingReason(row)}</p>}
              </div>
            );
          })}
        </dl>
      )}
    </section>
  );
}
