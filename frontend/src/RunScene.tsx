import { type ReactNode, useMemo } from "react";
import { text, numeric, type Row } from "./api";
import { Value } from "./components";
import { metricHelp, windowLabel } from "./labels";
import { SceneMonitoring } from "./SceneCharts";
import "./run-scene.css";

interface RunSceneProps {
  id: string;
  run?: Row;
  trials: Row[];
  metrics: Row[];
  updatedAt: number;
  stale: boolean;
  params: URLSearchParams;
  onTrial: (id: string) => void;
  onRange?: (from: number, to: number) => void;
  onDiagnostic: (relative?: string) => void;
  metricControls: ReactNode;
  timeControls: ReactNode;
  paused?: boolean;
}

function trialLabel(row: Row) {
  const ordinal = numeric(row.ordinal);
  return ordinal === null ? text(row.name) : "轮次 " + (ordinal + 1);
}

export default function RunScene({
  id,
  run,
  trials,
  metrics,
  updatedAt,
  stale,
  params,
  onTrial,
  onRange,
  onDiagnostic,
  metricControls,
  timeControls,
  paused = false,
}: RunSceneProps) {
  const selected = params.get("trial") || "";
  const window = params.get("window") || "overall";
  const selectedTrial = trials.find((trial) => trial.trial_id === selected);
  const selectedName = selected
    ? selectedTrial
      ? trialLabel(selectedTrial)
      : selected
    : "任务汇总";
  const scopedMetrics = metrics.filter(
    (row) =>
      row.scope === (selected ? "trial" : "run") &&
      row.scope_id === (selected || id),
  );
  const scopeLabels = useMemo(
    () =>
      Object.fromEntries(
        trials.map((trial) => [text(trial.trial_id), trialLabel(trial)]),
      ),
    [trials],
  );
  return (
    <section className="run-scene" aria-label="性能测试工作区">
      <section className="scene-overview" aria-label="当前范围性能指标">
        <div
          className="scene-totals"
          role="group"
          aria-label="当前范围性能指标"
        >
          {[
            {
              metric: "workload_rps",
              statistic: "value",
              label: "请求处理速率",
            },
            { metric: "ttft", statistic: "p99", label: "首个输出耗时 · P99" },
          ].map(({ metric, statistic, label }) => {
            const row = scopedMetrics.find(
              (item) => item.metric === metric && item.statistic === statistic,
            );
            return (
              <div key={metric} title={metricHelp(metric)}>
                <span>{label}</span>
                {row ? (
                  <Value row={row} />
                ) : (
                  <strong className="scene-no-value">
                    {selected ? "尚未取得" : "按轮次查看"}
                  </strong>
                )}
              </div>
            );
          })}
          <span
            className="scene-scope"
            title={
              selectedName +
              " · " +
              windowLabel(window) +
              (stale
                ? " · 更新失败，保留上次结果"
                : updatedAt
                  ? " · " + new Date(updatedAt).toLocaleTimeString()
                  : "")
            }
          >
            {selectedName}
          </span>
          <div
            className="scene-metric-controls"
            role="group"
            aria-label="指标统计口径"
          >
            <label className="scene-trial-select">
              轮次
              <select
                aria-label="现场轮次"
                value={selected}
                onChange={(event) => onTrial(event.target.value)}
              >
                <option value="">全部测试轮次</option>
                {trials.map((trial) => (
                  <option
                    key={text(trial.trial_id)}
                    value={text(trial.trial_id)}
                    title={text(trial.name) + " · " + text(trial.trial_id)}
                  >
                    {trialLabel(trial)}
                  </option>
                ))}
              </select>
            </label>
            {metricControls}
            <div
              className="scene-time-controls"
              role="group"
              aria-label="趋势时间范围"
            >
              {timeControls}
            </div>
            <button
              className="scene-monitor-link"
              aria-label="查看服务与 GPU 监控 →"
              onClick={() =>
                onDiagnostic(
                  typeof run?.run_url === "string" ? run.run_url : undefined,
                )
              }
            >
              监控 ↗
            </button>
          </div>
        </div>
      </section>
      <SceneMonitoring
        id={id}
        params={params}
        active={["preparing", "starting", "started", "running"].includes(
          text(run?.status),
        )}
        onRange={onRange}
        scopeLabels={scopeLabels}
        trials={trials}
        paused={paused}
      />
    </section>
  );
}
