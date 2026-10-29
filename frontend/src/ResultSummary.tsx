import type { ReactNode } from "react";
import type { Row } from "./api";
import { CaretRightIcon } from "@phosphor-icons/react";
import {
  displayUnit,
  displayValue,
  formatResultNumber,
  missingReason,
} from "./result-dashboard-model";
import "./result-summary.css";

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
}: {
  rows: Row[];
  scopeId: string;
  scope: "run" | "trial";
  controls: ReactNode;
  onTrial: (id: string) => void;
}) {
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
      {perTrial ? (
        <div className="table-scroll result-summary-trials">
          <table>
            <caption>按轮次查看已保存的统计，不合并不同负载。</caption>
            <thead>
              <tr>
                <th scope="col">测试轮次</th>
                {METRICS.map(([, , label]) => (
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
                  {METRICS.map(([metric, statistic, label]) => {
                    const row = rows.find(
                      (row) =>
                        row.scope === "trial" &&
                        row.scope_id === id &&
                        row.metric === metric &&
                        row.statistic === statistic,
                    );
                    const value = displayValue(row);
                    return (
                      <td
                        key={metric}
                        data-label={label}
                        title={value === null ? missingReason(row) : undefined}
                      >
                        {value === null ? (
                          <span className="muted">
                            不可用 · {missingReason(row)}
                          </span>
                        ) : (
                          <>
                            <strong>{formatResultNumber(value)}</strong>{" "}
                            <span className="muted">{displayUnit(row)}</span>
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
          {METRICS.map(([metric, statistic, label]) => {
            const row = rows.find(
              (row) =>
                row.scope === scope &&
                row.scope_id === scopeId &&
                row.metric === metric &&
                row.statistic === statistic,
            );
            const value = displayValue(row);
            return (
              <div key={metric}>
                <dt>{label}</dt>
                <dd>
                  <strong>
                    {value === null ? "不可用" : formatResultNumber(value)}
                  </strong>
                  {value !== null && <span>{displayUnit(row)}</span>}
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
