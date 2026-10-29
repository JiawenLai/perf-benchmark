import { useId, useMemo, useState } from "react";
import { numeric, text, type Row } from "./api";
import {
  isRemovedMetric,
  metricLabel,
  reasonLabel,
  stateLabel,
  statisticLabel,
} from "./labels";

const GROUPS = [
  {
    id: "latency",
    label: "时间与延迟",
    description: "按请求、客户端阶段和会话查看耗时，统一显示为毫秒。",
    sections: [
      { label: "请求延迟", metrics: ["ttft", "tpot", "itl", "e2e"] },
      {
        label: "客户端耗时",
        metrics: [
          "time_to_last_output",
          "response_drain",
          "turn_total_duration",
        ],
      },
      {
        label: "会话耗时",
        metrics: [
          "session_duration",
          "session_first_turn_ttft",
          "session_subsequent_turn_ttft",
        ],
      },
      {
        label: "调度与统计时段",
        metrics: [
          "request_queue_delay",
          "session_queue_delay",
          "scheduler_lag",
          "scheduler_lag_max",
          "drain_duration",
          "window_duration",
        ],
      },
    ],
  },
  {
    id: "throughput",
    label: "吞吐与速率",
    description: "整体吞吐采用正式汇总值；单请求吞吐单独展示分布。",
    sections: [
      {
        label: "整体吞吐",
        metrics: [
          "workload_rps",
          "workload_prompt",
          "workload_completion",
          "workload_total",
        ],
      },
      {
        label: "单请求吞吐",
        metrics: ["prefill_throughput", "decode_throughput"],
      },
      {
        label: "到达速率",
        metrics: [
          "offered_rps",
          "admitted_rps",
          "completed_rps",
          "actual_request_rate",
          "target_request_rate",
          "actual_session_rate",
          "target_session_rate",
        ],
      },
      {
        label: "有效吞吐",
        metrics: ["goodput_rate", "goodput_percentage", "goodput_qualified"],
      },
      {
        label: "服务 goodput",
        metrics: [
          "request_goodput",
          "output_token_goodput",
          "slo_attainment",
          "slo_conforming",
          "slo_determined",
          "slo_attainment_ttft",
          "slo_conforming_ttft",
          "slo_determined_ttft",
          "slo_attainment_tpot",
          "slo_conforming_tpot",
          "slo_determined_tpot",
          "slo_attainment_e2el",
          "slo_conforming_e2el",
          "slo_determined_e2el",
          "goodput_slo_ttft_ms",
          "goodput_slo_tpot_ms",
          "goodput_slo_e2el_ms",
        ],
      },
    ],
  },
  {
    id: "tokens",
    label: "Token 数量",
    description: "每请求数量与累计数量分开，保留估算指标的标识。",
    sections: [
      { label: "每请求 Token", metrics: ["input_tokens", "output_tokens"] },
      {
        label: "Token 汇总",
        metrics: [
          "total_prompt_tokens",
          "total_completion_tokens",
          "mean_input_tokens",
          "mean_output_tokens",
        ],
      },
      {
        label: "输出事件估算",
        metrics: [
          "output_tokens_per_event_estimate",
          "speculative_acceptance_proxy",
        ],
      },
    ],
  },
  {
    id: "concurrency",
    label: "并发与队列",
    description: "区分请求并发、会话并发和等待队列。",
    sections: [
      {
        label: "请求并发",
        metrics: [
          "actual_in_flight_concurrency",
          "pre_output_concurrency",
          "output_concurrency",
          "target_concurrency",
          "successful_concurrency",
          "request_pending_depth",
        ],
      },
      {
        label: "会话并发",
        metrics: [
          "actual_active_sessions",
          "target_active_sessions",
          "reserved_sessions",
          "session_pending_depth",
          "demand_limited",
        ],
      },
    ],
  },
  {
    id: "requests",
    label: "请求与会话",
    description: "执行结果、重试与会话完整性均来自正式结果。",
    sections: [
      {
        label: "请求结果",
        metrics: [
          "offered",
          "admitted",
          "succeeded",
          "failed",
          "cancelled",
          "success_rate",
        ],
      },
      {
        label: "取消",
        metrics: [
          "cancellation_rate",
          "policy_cancelled",
          "policy_cancellation_rate",
        ],
      },
      {
        label: "执行与重试",
        metrics: [
          "attempts",
          "retries",
          "failed_attempts",
          "cancelled_attempts",
        ],
      },
      {
        label: "会话结果",
        metrics: [
          "sessions_started",
          "sessions_completed",
          "sessions_failed",
          "session_success_rate",
        ],
      },
      {
        label: "会话完整性",
        metrics: [
          "session_turns",
          "session_expected_turns_total",
          "session_completed_turns_total",
          "session_incomplete_count",
        ],
      },
    ],
  },
  {
    id: "cache",
    label: "Token 缓存",
    description:
      "usage 缓存与 vLLM Prometheus 测量窗口差分分开显示；观测失败标为不可用。",
    sections: [
      {
        label: "缓存用量",
        metrics: [
          "total_cached_tokens",
          "total_new_prompt_tokens",
          "workload_cached_prompt",
          "workload_new_prompt",
        ],
      },
      {
        label: "缓存命中",
        metrics: [
          "token_cache_hit_requests",
          "token_cache_request_hit_rate",
          "token_cache_token_hit_rate",
        ],
      },
      {
        label: "缓存覆盖",
        metrics: [
          "token_cache_observable_requests",
          "token_cache_observation_rate",
        ],
      },
      {
        label: "vLLM 前缀缓存",
        metrics: [
          "prefix_cache_query_tokens",
          "prefix_cache_hit_tokens",
          "prefix_cache_hit_rate",
        ],
      },
    ],
  },
  {
    id: "other",
    label: "其他指标",
    description: "保留扩展指标及其原始统计口径。",
    sections: [],
  },
];

export const RESULT_METRIC_GROUPS = GROUPS.map(
  ({ id, label, description }) => ({ id, label, description }),
);
const KNOWN_METRICS = new Set(
  GROUPS.flatMap((group) =>
    group.sections.flatMap((section) => section.metrics),
  ),
);
const PRIMARY_STATISTICS = ["am", "p50", "p90", "p95", "p99", "min", "max"];
const SAMPLE_STATISTICS = new Set(["n", "eligible_n"]);
const SHORT_METRICS: Record<string, string> = {
  ttft: "TTFT",
  tpot: "TPOT",
  itl: "ITL",
  e2e: "E2E",
};
const SHORT_STATISTICS: Record<string, string> = {
  value: "汇总",
  am: "Mean",
  p50: "P50",
  p90: "P90",
  p95: "P95",
  p99: "P99",
  min: "Min",
  max: "Max",
};
const ADDITIONAL_SECTIONS: Record<string, { after: number; label: string }> = {
  latency: { after: 1, label: "更多时间指标" },
  throughput: { after: 2, label: "更多吞吐指标" },
  tokens: { after: 2, label: "输出事件估算" },
};
const metricName = (metric: string) =>
  SHORT_METRICS[metric] ?? metricLabel(metric);
const statName = (statistic: string) =>
  SHORT_STATISTICS[statistic] ?? statisticLabel(statistic);
const shownUnit = (row: Row) =>
  row.unit === "s" && !SAMPLE_STATISTICS.has(String(row.statistic))
    ? "ms"
    : row.unit === "ratio" && !SAMPLE_STATISTICS.has(String(row.statistic))
      ? "%"
      : text(row.unit);

function shownValue(row: Row): string {
  const value = numeric(row.value);
  if (value == null)
    return typeof row.value === "boolean"
      ? row.value
        ? "是"
        : "否"
      : text(row.value_text ?? row.value);
  const factor = SAMPLE_STATISTICS.has(String(row.statistic))
    ? 1
    : row.unit === "s"
      ? 1000
      : row.unit === "ratio"
        ? 100
        : 1;
  return (value * factor).toLocaleString("zh-CN", {
    maximumSignificantDigits: 6,
  });
}

type MatrixProps = {
  rows: Row[];
  metrics: string[];
  statistics: string[];
  label: string;
};

function MatrixTable({ rows, metrics, statistics, label }: MatrixProps) {
  const evidenceId = useId();
  const [selected, setSelected] = useState<string | null>(null);
  const lookup = useMemo(
    () =>
      new Map(
        rows.map((row) => [JSON.stringify([row.metric, row.statistic]), row]),
      ),
    [rows],
  );
  const selectedRow = selected ? lookup.get(selected) : undefined;
  const units = metrics.map((metric) => [
    ...new Set(
      rows
        .filter(
          (row) =>
            row.metric === metric && statistics.includes(String(row.statistic)),
        )
        .map(shownUnit),
    ),
  ]);
  return (
    <>
      <div
        className="result-matrix-scroll"
        role="region"
        aria-label={`${label}，可横向滚动`}
        tabIndex={0}
      >
        <table className="result-matrix-table" aria-label={label}>
          <thead>
            <tr>
              <th scope="col">统计值</th>
              {metrics.map((metric, index) => (
                <th scope="col" key={metric}>
                  <span
                    className="result-matrix-metric"
                    title={metricLabel(metric)}
                  >
                    {metricName(metric)}
                  </span>
                  <span className="result-matrix-unit">
                    {units[index].length === 1
                      ? `(${units[index][0]})`
                      : "（单位见数值）"}
                  </span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {statistics.map((statistic) => (
              <tr key={statistic}>
                <th scope="row" title={statisticLabel(statistic)}>
                  {statName(statistic)}
                </th>
                {metrics.map((metric, index) => {
                  const key = JSON.stringify([metric, statistic]);
                  const row = lookup.get(key);
                  const available =
                    row?.availability === "available" &&
                    (row.value != null || row.value_text != null);
                  return (
                    <td key={metric}>
                      {row ? (
                        <button
                          type="button"
                          className={`result-cell ${available ? "result-cell-available" : "result-cell-unavailable"}`}
                          aria-label={`${metricName(metric)} · ${statName(statistic)}：${available ? shownValue(row) + " " + shownUnit(row) : "不可用"}，查看数据说明`}
                          aria-expanded={selected === key}
                          aria-controls={evidenceId}
                          onClick={() =>
                            setSelected(selected === key ? null : key)
                          }
                        >
                          {available ? shownValue(row) : "N/A"}
                          {available && units[index].length > 1 && (
                            <small> {shownUnit(row)}</small>
                          )}
                        </button>
                      ) : (
                        <span
                          className="result-cell-missing"
                          aria-label="未记录"
                        >
                          未记录
                        </span>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {selectedRow && (
        <aside
          id={evidenceId}
          className="result-matrix-evidence"
          aria-label="指标数据说明"
          aria-live="polite"
        >
          <div className="result-matrix-evidence-heading">
            <strong>
              {metricName(String(selectedRow.metric))} ·{" "}
              {statName(String(selectedRow.statistic))}
            </strong>
            <button
              type="button"
              onClick={() => setSelected(null)}
              aria-label="关闭数据说明"
            >
              关闭
            </button>
          </div>
          <dl>
            <div>
              <dt>数据状态</dt>
              <dd>
                {stateLabel(selectedRow.availability)} ·{" "}
                {stateLabel(selectedRow.state)}
              </dd>
            </div>
            {selectedRow.reason != null && (
              <div>
                <dt>说明</dt>
                <dd>
                  {reasonLabel(selectedRow.reason)}{" "}
                  <code>{text(selectedRow.reason)}</code>
                </dd>
              </div>
            )}
            <div>
              <dt>原始值</dt>
              <dd>
                {selectedRow.availability === "available"
                  ? `${text(selectedRow.value_text ?? selectedRow.value)} ${text(selectedRow.unit)}`
                  : "N/A"}
              </dd>
            </div>
            <div>
              <dt>来源</dt>
              <dd>{text(selectedRow.source)}</dd>
            </div>
            <div>
              <dt>计算版本</dt>
              <dd>{text(selectedRow.formula_version)}</dd>
            </div>
            <div>
              <dt>范围</dt>
              <dd>
                {text(selectedRow.scope)} · {text(selectedRow.scope_id)}
              </dd>
            </div>
          </dl>
          {shownUnit(selectedRow) !== selectedRow.unit && (
            <p className="result-matrix-conversion">
              仅转换显示单位：
              {selectedRow.unit === "s"
                ? "秒 × 1,000 = 毫秒"
                : "比例 × 100 = 百分比"}
              。原始结果保持不变。
            </p>
          )}
        </aside>
      )}
    </>
  );
}

function MetricSection({
  rows,
  metrics,
  label,
}: Omit<MatrixProps, "statistics">) {
  const present = metrics.filter((metric) =>
    rows.some((row) => row.metric === metric),
  );
  const sectionRows = rows.filter((row) =>
    present.includes(String(row.metric)),
  );
  const scalarMetrics = present.filter((metric) =>
    sectionRows.some(
      (row) => row.metric === metric && row.statistic === "value",
    ),
  );
  const distributionMetrics = present.filter((metric) =>
    sectionRows.some(
      (row) => row.metric === metric && row.statistic !== "value",
    ),
  );
  const distributionRows = sectionRows.filter(
    (row) => row.statistic !== "value",
  );
  const statistics = [
    ...new Set(distributionRows.map((row) => String(row.statistic))),
  ];
  const primary = PRIMARY_STATISTICS.filter((statistic) =>
    statistics.includes(statistic),
  );
  const extra = statistics.filter(
    (statistic) =>
      !PRIMARY_STATISTICS.includes(statistic) &&
      !SAMPLE_STATISTICS.has(statistic),
  );
  const samples = statistics.filter((statistic) =>
    SAMPLE_STATISTICS.has(statistic),
  );
  if (!present.length) return null;
  return (
    <section className="result-matrix-section" aria-label={label}>
      <h3>{label}</h3>
      {scalarMetrics.length > 0 && (
        <MatrixTable
          rows={sectionRows}
          metrics={scalarMetrics}
          statistics={["value"]}
          label={`${label} · 汇总`}
        />
      )}
      {primary.length > 0 && (
        <MatrixTable
          rows={distributionRows}
          metrics={distributionMetrics}
          statistics={primary}
          label={`${label} · 分布`}
        />
      )}
      {(extra.length > 0 || samples.length > 0) && (
        <details className="result-matrix-more">
          <summary>更多统计与样本数</summary>
          {extra.length > 0 && (
            <MatrixTable
              rows={distributionRows}
              metrics={distributionMetrics}
              statistics={extra}
              label={`${label} · 更多统计`}
            />
          )}
          {samples.length > 0 && (
            <MatrixTable
              rows={distributionRows}
              metrics={distributionMetrics}
              statistics={samples}
              label={`${label} · 样本数`}
            />
          )}
        </details>
      )}
    </section>
  );
}

export default function ResultMetrics({
  rows,
  group,
  scopeLabels,
}: {
  rows: Row[];
  group: string;
  scopeLabels: Record<string, string>;
}) {
  const visibleRows = useMemo(
    () => rows.filter((row) => !isRemovedMetric(String(row.metric))),
    [rows],
  );
  const groups = GROUPS.filter(
    (entry) => group === "all" || entry.id === group,
  );
  const scopes = useMemo(() => {
    const result = new Map<string, Row[]>();
    for (const row of visibleRows) {
      const key = JSON.stringify([row.scope, row.scope_id]);
      if (!result.has(key)) result.set(key, []);
      result.get(key)!.push(row);
    }
    return [...result.entries()];
  }, [visibleRows]);
  const hasMetrics = groups.some((entry) =>
    visibleRows.some((row) =>
      entry.id === "other"
        ? !KNOWN_METRICS.has(String(row.metric))
        : entry.sections.some((section) =>
            section.metrics.includes(String(row.metric)),
          ),
    ),
  );
  if (!hasMetrics)
    return (
      <div className="result-matrix-empty" role="status">
        当前范围没有这组指标记录。
      </div>
    );
  return (
    <div className="result-matrix">
      {scopes.map(([key, scopeRows]) => {
        const first = scopeRows[0];
        const scopeName =
          scopeLabels[String(first.scope_id)] ??
          (first.scope === "run"
            ? "整个测试"
            : String(first.name ?? first.scope_id));
        const sections = groups
          .flatMap((entry) => {
            if (entry.id !== "other") {
              const additional = ADDITIONAL_SECTIONS[entry.id];
              return entry.sections.map((section, index) => ({
                ...section,
                disclosure:
                  additional && index >= additional.after
                    ? additional.label
                    : null,
              }));
            }
            const custom = [
              ...new Set(scopeRows.map((row) => String(row.metric))),
            ].filter((metric) => !KNOWN_METRICS.has(metric));
            return Array.from(
              { length: Math.ceil(custom.length / 5) },
              (_, index) => ({
                label: custom.length > 5 ? `其他指标 ${index + 1}` : "其他指标",
                metrics: custom.slice(index * 5, index * 5 + 5),
                disclosure: null,
              }),
            );
          })
          .filter((section) =>
            scopeRows.some((row) =>
              section.metrics.includes(String(row.metric)),
            ),
          );
        if (!sections.length) return null;
        return (
          <section
            className="result-matrix-scope"
            key={key}
            aria-label={scopeName}
          >
            <div className="result-matrix-scope-heading">
              <h2>{scopeName}</h2>
              <span>{stateLabel(first.state)}</span>
            </div>
            {sections
              .filter((section) => !section.disclosure)
              .map((section) => (
                <MetricSection
                  key={section.label}
                  rows={scopeRows}
                  {...section}
                />
              ))}
            {[...new Set(sections.map((section) => section.disclosure))]
              .filter((disclosure) => disclosure != null)
              .map((disclosure) => (
                <details className="result-matrix-additional" key={disclosure}>
                  <summary>{disclosure}</summary>
                  {sections
                    .filter((section) => section.disclosure === disclosure)
                    .map((section) => (
                      <MetricSection
                        key={section.label}
                        rows={scopeRows}
                        {...section}
                      />
                    ))}
                </details>
              ))}
          </section>
        );
      })}
      <p className="result-matrix-legend">
        N/A 表示已有不可用记录；未记录表示没有该统计值。点击数值或 N/A
        查看数据说明。
      </p>
    </div>
  );
}
