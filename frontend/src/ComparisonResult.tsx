import { lazy, Suspense, type RefObject } from "react";
import { Link } from "react-router-dom";
import { numeric, text, type Row } from "./api";
import { ChartBoundary, Json, Panel, Table } from "./components";
import {
  conditionLabel,
  fieldLabel,
  isRemovedMetric,
  metricLabel,
  reasonLabel,
  stateLabel,
  statisticLabel,
  windowLabel,
} from "./labels";
import { metricDisplay } from "./metric-options";
import { formatResultNumber } from "./result-dashboard-model";
const Plot = lazy(() => import("./Plot"));

export interface Comparison {
  conditions: Row[];
  metrics: Row[];
  load_qualified: boolean[];
  repetitions: Row[];
  quality: Row[];
  source_content: string;
  directly_comparable: boolean;
}

function MetricDifferences({ rows, label }: { rows: Row[]; label: string }) {
  const columns = [
    "metric",
    "statistic",
    "window",
    "baseline",
    "candidate",
    "delta",
    "relative_delta",
    "decision",
    "reason",
    "max_regression_ratio",
  ];
  return (
    <div className="table-scroll">
      <table aria-label={label}>
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column} title={column}>
                {fieldLabel(column)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows
            .filter((row) => !isRemovedMetric(text(row.metric)))
            .map((row, index) => (
              <tr key={index}>
                {columns.map((column) => {
                  const raw = row[column];
                  if (["baseline", "candidate", "delta"].includes(column)) {
                    const { value, unit } = metricDisplay({
                      ...row,
                      value: raw,
                      availability: "available",
                    });
                    return (
                      <td key={column}>
                        <span title={`${text(raw)} ${text(row.unit)}`}>
                          {value === null ? (
                            "未记录"
                          ) : (
                            <>
                              {formatResultNumber(value)} <small>{unit}</small>
                            </>
                          )}
                        </span>
                      </td>
                    );
                  }
                  if (
                    ["relative_delta", "max_regression_ratio"].includes(column)
                  ) {
                    const value = numeric(raw);
                    return (
                      <td key={column} title={text(raw)}>
                        {value === null
                          ? column === "relative_delta"
                            ? "未知"
                            : "未设置"
                          : `${formatResultNumber(value * 100)}%`}
                      </td>
                    );
                  }
                  return (
                    <td key={column} title={text(raw)}>
                      {column === "metric"
                        ? metricLabel(text(raw))
                        : column === "statistic"
                          ? statisticLabel(text(raw))
                          : column === "window"
                            ? windowLabel(text(raw))
                            : column === "decision"
                              ? stateLabel(raw)
                              : raw == null
                                ? "—"
                                : reasonLabel(raw)}
                    </td>
                  );
                })}
              </tr>
            ))}
        </tbody>
      </table>
    </div>
  );
}

export default function ComparisonResult({
  data,
  baseline,
  candidate,
  baselineTrial,
  candidateTrial,
  returnTo,
  conclusionRef,
}: {
  data: Comparison;
  baseline: string;
  candidate: string;
  baselineTrial: string | null;
  candidateTrial: string | null;
  returnTo: string;
  conclusionRef: RefObject<HTMLDivElement | null>;
}) {
  const blockers = data.conditions.flatMap((row) => {
    const name = conditionLabel(text(row.condition));
    const reasons = [];
    if (row.verified === false) reasons.push(`${name}：未核实`);
    if (row.changed === true && row.allowed_change !== true)
      reasons.push(`${name}：已变化，未允许此变化`);
    return reasons;
  });
  const resultLink = (id: string, trial: string | null) =>
    `/runs/${encodeURIComponent(id)}?${new URLSearchParams({ ...(trial ? { trial } : {}), return_to: returnTo })}`;
  const groups = [
    {
      title: "时延",
      rows: data.metrics.filter((row) =>
        ["ttft", "itl", "tpot", "e2e"].includes(text(row.metric)),
      ),
    },
    {
      title: "吞吐与速率",
      rows: data.metrics.filter((row) =>
        /throughput|_rate$/.test(text(row.metric)),
      ),
    },
    {
      title: "其他指标",
      rows: data.metrics.filter(
        (row) =>
          !["ttft", "itl", "tpot", "e2e"].includes(text(row.metric)) &&
          !/throughput|_rate$/.test(text(row.metric)),
      ),
    },
  ];
  const units = new Map<string, Row[]>();
  for (const row of data.metrics) {
    if (row.reason != null) continue;
    const unit = text(row.unit);
    if (!units.has(unit)) units.set(unit, []);
    units.get(unit)!.push(row);
  }
  return (
    <>
      <div
        ref={conclusionRef}
        role="region"
        aria-label="比较结论"
        tabIndex={-1}
        className={`notice ${
          data.directly_comparable &&
          data.load_qualified[0] === true &&
          data.load_qualified[1] === true
            ? "success"
            : "warning"
        }`}
      >
        <h2>比较结论</h2>
        <p>
          {data.directly_comparable
            ? "测试条件满足比较要求。"
            : "测试条件尚未满足直接比较要求。"}{" "}
          {data.source_content}。
        </p>
        {!!blockers.length && (
          <ul className="compare-condition-blockers">
            {blockers.map((blocker) => (
              <li key={blocker}>{blocker}</li>
            ))}
          </ul>
        )}
        {!data.directly_comparable && !blockers.length && (
          <p>条件证据不足，响应未提供具体阻塞原因，请查看完整比较依据。</p>
        )}
        {(["基准", "候选"] as const).map((side, index) => {
          if (data.load_qualified[index] === true) return null;
          const repetition = data.repetitions[index];
          return (
            <p key={side}>
              {side}
              {data.load_qualified[index] === false
                ? "负载检查未通过"
                : "负载证据未记录"}
              {repetition
                ? `（所选 ${text(repetition.selected)} 轮，有效 ${text(repetition.valid)} 轮，无效 ${text(repetition.invalid)} 轮）`
                : ""}
              。
              具体失败原因证据不足，请查看结果中的负载有效性与执行状态后重新测试。
            </p>
          );
        })}
        {data.metrics.some((row) => row.reason != null) && (
          <ul>
            {data.metrics
              .filter((row) => row.reason != null)
              .map((row, index) => (
                <li key={index}>
                  {metricLabel(text(row.metric))} /{" "}
                  {statisticLabel(text(row.statistic))}：
                  {reasonLabel(row.reason)}
                </li>
              ))}
          </ul>
        )}
        <p className="compare-result-actions">
          <Link to={resultLink(baseline, baselineTrial)}>查看基准结果</Link>
          <Link to={resultLink(candidate, candidateTrial)}>查看候选结果</Link>
        </p>
      </div>
      <Panel title="指标差异与结论">
        <p className="muted">
          差异和判定使用服务端结果。未设退化上限时仅展示差异；条件或负载证据不足时，不能据此确认容量或性能改善。数值已精简显示，悬停或展开原始判定可查看完整精度。
        </p>
        {groups
          .filter((group) => group.rows.length)
          .map((group) => (
            <section
              className="compare-metric-group"
              key={group.title}
              aria-label={group.title}
            >
              <h3>{group.title}</h3>
              <MetricDifferences
                rows={group.rows}
                label={group.title + "对比"}
              />
            </section>
          ))}
        {!data.metrics.length && (
          <p className="empty">此比较尚无指标记录。请调整比较指标后重试。</p>
        )}
        <ChartBoundary>
          <Suspense fallback={<p>加载图表…</p>}>
            {[...units].map(([unit, rows]) => (
              <Plot
                key={unit}
                rows={rows}
                title={"指标变化 · " + unit}
                identity={baseline + "-" + candidate + "-" + unit}
                comparison
              />
            ))}
          </Suspense>
        </ChartBoundary>
      </Panel>
      <details className="compare-result-evidence">
        <summary>测试条件与完整比较依据</summary>
        <Panel title="测试条件与负载有效性">
          <Table
            rows={data.conditions}
            columns={["condition", "changed", "allowed_change", "verified"]}
          />
          <p>
            基准结果：
            {data.load_qualified[0]
              ? "负载有效性检查通过"
              : "尚未满足负载有效性要求"}
            ；待比较结果：
            {data.load_qualified[1]
              ? "负载有效性检查通过"
              : "尚未满足负载有效性要求"}
            。
          </p>
          <details>
            <summary>查看比较依据与原始判定</summary>
            <Json value={data} />
          </details>
        </Panel>
      </details>
    </>
  );
}
