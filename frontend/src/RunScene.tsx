import { type ReactNode, useMemo } from "react";
import { text, type Row } from "./api";
import { trialLabel } from "./labels";
import PerformanceOverview from "./PerformanceOverview";
import { SceneMonitoring } from "./SceneCharts";
import TrialBar from "./TrialBar";
import "./run-scene.css";

interface RunSceneProps {
  id: string;
  run?: Row;
  trials: Row[];
  metrics: Row[];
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
  const selectedTrial = trials.find((trial) => trial.trial_id === selected);
  const selectedName = selected
    ? selectedTrial
      ? trialLabel(selectedTrial)
      : selected
    : "全部轮次";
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
      <PerformanceOverview
        rows={metrics}
        scope={selected ? "trial" : "run"}
        scopeId={selected || id}
      >
        <span>{selectedName}</span>
        {metricControls}
      </PerformanceOverview>
      {selectedTrial?.status === "pending" ? (
        <p className="scene-pending" role="status">
          此轮次尚未开始，开始后显示负载与响应数据。
        </p>
      ) : (
        <SceneMonitoring
          onSettings={onSettings}
          onOpenDiagnostics={onDiagnostic}
          id={id}
          params={params}
          active={["preparing", "starting", "started", "running"].includes(
            text(run?.status),
          )}
          onRange={onRange}
          scopeLabels={scopeLabels}
          trials={trials}
          paused={paused}
          tools={
            <div
              className="scene-time-controls"
              role="group"
              aria-label="趋势时间范围"
            >
              {timeControls}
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
          }
        />
      )}
    </section>
  );
}
