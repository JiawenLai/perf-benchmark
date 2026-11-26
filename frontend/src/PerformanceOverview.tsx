import type { ReactNode } from "react";
import type { Row } from "./api";
import { metricHelp } from "./labels";
import { metricDisplay } from "./metric-options";
import { missingReason } from "./result-dashboard-model";
import { formatChartNumber } from "./chart-model";
import "./performance-overview.css";

const metrics = [
  ["ttft", "p90", "TTFT", "P90"],
  ["tpot", "am", "TPOT", "均值"],
  ["itl", "am", "ITL", "均值"],
  ["e2e", "am", "E2E", "均值"],
  ["workload_rps", "value", "请求吞吐", ""],
] as const;

export function hasRunOverview(rows: Row[], runId: string) {
  return rows.some(
    (row) =>
      row.scope === "run" &&
      row.scope_id === runId &&
      metrics.some(
        ([metric, statistic]) =>
          row.metric === metric && row.statistic === statistic,
      ) &&
      metricDisplay(row).value !== null,
  );
}

export default function PerformanceOverview({
  rows,
  scope,
  scopeId,
  children,
}: {
  rows: Row[];
  scope: "run" | "trial";
  scopeId: string;
  children: ReactNode;
}) {
  const scoped = rows.filter(
    (row) => row.scope === scope && row.scope_id === scopeId,
  );
  return (
    <section className="performance-overview" aria-label="关键性能指标">
      <header>
        <h2>关键性能指标</h2>
        <div className="performance-scope">{children}</div>
      </header>
      <dl className="performance-figures">
        {metrics.map(([metric, statistic, label, caption]) => {
          const row = scoped.find(
            (row) => row.metric === metric && row.statistic === statistic,
          );
          const { value, unit } = metricDisplay(row);
          return (
            <div key={metric} data-metric={metric}>
              <dt title={metricHelp(metric)}>
                <span>{label}</span> {caption && <small>{caption}</small>}
              </dt>
              <dd title={value === null ? missingReason(row) : undefined}>
                {value === null ? (
                  <span className="performance-missing">
                    {row ? "不可用" : "尚无记录"}
                  </span>
                ) : (
                  <>
                    <strong>{formatChartNumber(value)}</strong>
                    <small>{unit}</small>
                  </>
                )}
              </dd>
            </div>
          );
        })}
      </dl>
    </section>
  );
}
