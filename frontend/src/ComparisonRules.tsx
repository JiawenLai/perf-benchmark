import type { ReactNode } from "react";
import type { Row } from "./api";
import { Panel } from "./components";
import MetricPicker from "./MetricPicker";
import {
  conditionLabel,
  fieldLabel,
  isRemovedMetric,
  reasonLabel,
  statisticLabel,
  windowLabel,
} from "./labels";

export interface Rule {
  metric: string;
  statistic: string;
  window: string;
  direction: string;
  threshold: string;
}
export interface ComparisonOptions {
  items: Row[];
  windows: Row[];
  conditions: { name: string; status: string }[];
}

export default function ComparisonRules({
  rules,
  catalogs,
  allowed,
  onAllowed,
  onEdit,
  onRemove,
  children,
}: {
  rules: Rule[];
  catalogs: (window: string) => (ComparisonOptions | undefined)[];
  allowed: string[];
  onAllowed: (names: string[]) => void;
  onEdit: (index: number, changes: Partial<Rule>) => void;
  onRemove: (index: number) => void;
  children: ReactNode;
}) {
  const conditions = new Map(
    catalogs(rules[0]?.window || "overall").flatMap(
      (catalog) =>
        catalog?.conditions.map(
          (condition) => [condition.name, condition] as const,
        ) ?? [],
    ),
  );
  return (
    <Panel title="设置比较方式">
      <details className="comparison-conditions">
        <summary>
          允许变化的测试条件
          {allowed.length ? ` · 已选 ${allowed.length} 项` : " · 未选择"}
        </summary>
        <p className="muted">
          只选择本次要验证的变化。未选择时要求条件一致；勾选不会将未知条件或无效负载变成可比结果。
        </p>
        <div className="comparison-condition-options">
          {[...new Set([...conditions.keys(), ...allowed])]
            .sort()
            .map((name) => (
              <label key={name}>
                <input
                  type="checkbox"
                  checked={allowed.includes(name)}
                  onChange={(e) =>
                    onAllowed(
                      e.target.checked
                        ? [...allowed, name]
                        : allowed.filter((key) => key !== name),
                    )
                  }
                />
                <span>
                  {conditionLabel(name)}
                  {!conditions.has(name)
                    ? "（未记录此条件）"
                    : catalogs(rules[0]?.window || "overall").some(
                          (catalog) =>
                            !catalog?.conditions.some(
                              (condition) =>
                                condition.name === name &&
                                condition.status !== "unknown",
                            ),
                        )
                      ? "（未核实）"
                      : ""}
                </span>
              </label>
            ))}
        </div>
      </details>
      {rules.map((rule, index) => {
        const options = catalogs(rule.window);
        const rows = options
          .flatMap((catalog) => catalog?.items ?? [])
          .filter((row) => !isRemovedMetric(String(row.metric)));
        const metricNames = [...new Set(rows.map((row) => String(row.metric)))];
        const statistics = [
          ...new Set(
            rows
              .filter((row) => row.metric === rule.metric)
              .map((row) => String(row.statistic)),
          ),
        ];
        const windows = [
          ...new Set([
            "overall",
            ...options.flatMap(
              (catalog) =>
                catalog?.windows.map((row) => String(row.window)) ?? [],
            ),
          ]),
        ];
        const choices = {
          metric: metricNames,
          statistic: statistics,
          window: windows,
        };
        return (
          <fieldset className="comparison-rule" key={index}>
            <legend>比较指标 {index + 1}</legend>
            {!rows.length && options.every(Boolean) && (
              <p className="notice" role="status">
                当前范围未记录比较指标。请在上方选择基准和候选的测试轮次。
              </p>
            )}
            <div className="toolbar rule">
              {(["metric", "statistic", "window"] as const).map((key) => {
                if (key === "metric")
                  return (
                    <MetricPicker
                      key={key}
                      value={rule.metric}
                      options={metricNames}
                      missing={
                        options.some((catalog) => !catalog)
                          ? "正在读取"
                          : "未记录"
                      }
                      onChange={(value) => {
                        const stats = [
                          ...new Set(
                            rows
                              .filter((row) => row.metric === value)
                              .map((row) => String(row.statistic)),
                          ),
                        ];
                        onEdit(index, {
                          metric: value,
                          statistic: stats.includes(rule.statistic)
                            ? rule.statistic
                            : stats.includes("p99")
                              ? "p99"
                              : stats[0] || "",
                        });
                      }}
                    />
                  );
                const label =
                  key === "statistic" ? statisticLabel : windowLabel;
                return (
                  <label key={key}>
                    {fieldLabel(key)}
                    <select
                      required
                      value={rule[key]}
                      onChange={(e) => {
                        const value = e.target.value;
                        const changes: Partial<Rule> = { [key]: value };
                        onEdit(index, changes);
                      }}
                    >
                      {!choices[key].includes(rule[key]) && (
                        <option value={rule[key]}>
                          {label(rule[key])}（
                          {options.some((catalog) => !catalog)
                            ? "正在读取"
                            : "未记录"}
                          ）
                        </option>
                      )}
                      {choices[key].map((value) => (
                        <option key={value} value={value}>
                          {label(value)}
                        </option>
                      ))}
                    </select>
                  </label>
                );
              })}
              <label>
                哪种变化更好
                <select
                  value={rule.direction}
                  onChange={(e) => onEdit(index, { direction: e.target.value })}
                >
                  <option value="lower">越低越好</option>
                  <option value="higher">越高越好</option>
                </select>
              </label>
              <label>
                可接受的退化上限（选填）
                <input
                  type="number"
                  min="0"
                  step="0.01"
                  value={rule.threshold}
                  onChange={(e) => onEdit(index, { threshold: e.target.value })}
                  placeholder="0.05 表示 5%；留空只看差异"
                />
              </label>
              {rules.length > 1 && (
                <button type="button" onClick={() => onRemove(index)}>
                  移除指标
                </button>
              )}
            </div>
            <div
              className="comparison-metric-evidence"
              aria-label={`比较指标 ${index + 1} 可用性`}
            >
              {options.map((catalog, side) => {
                const row = catalog?.items.find(
                  (row) =>
                    row.metric === rule.metric &&
                    row.statistic === rule.statistic,
                );
                return (
                  <p key={side}>
                    <strong>{side === 0 ? "基准" : "候选"}</strong>：
                    {!catalog
                      ? "正在读取…"
                      : !row
                        ? "未记录此统计值"
                        : row.availability === "available"
                          ? `可用 · ${row.unit}`
                          : `不可用 · ${reasonLabel(row.reason)}`}
                  </p>
                );
              })}
            </div>
          </fieldset>
        );
      })}
      {children}
    </Panel>
  );
}
