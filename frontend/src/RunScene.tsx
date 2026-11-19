import { type ReactNode, useMemo } from "react";
import { text, type Row } from "./api";
import { Value } from "./components";
import { metricHelp, windowLabel, trialLabel } from "./labels";
import { SceneMonitoring } from "./SceneCharts";
import TrialBar from "./TrialBar";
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
  onSettings: (values: Record<string, string>) => void;
  onRange?: (from: number, to: number) => void;
  onDiagnostic: (relative?: string) => void;
  metricControls: ReactNode;
  timeControls: ReactNode;
  paused?: boolean;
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
  onSettings,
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
    : "全部轮次";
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
      <TrialBar trials={trials} selected={selected} onSelect={onTrial} />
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
            { metric: "ttft", statistic: "p90", label: "首个输出耗时 P90" },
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
              aria-label="查看服务与 GPU / NPU 监控 →"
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
      {selectedTrial?.status === "pending" ? (
        <p className="scene-pending" role="status">
          此轮次尚未开始，开始后显示负载与响应数据。
        </p>
      ) : (
        <SceneMonitoring
          onSettings={onSettings}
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
      )}
    </section>
  );
}
