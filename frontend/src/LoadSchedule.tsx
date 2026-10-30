import { lazy, Suspense } from "react";
import { numeric, path, text, useRead, type Row } from "./api";
import { ChartBoundary } from "./components";
import { metricLabel, reasonLabel } from "./labels";
import { formatResultNumber, objectRow } from "./result-dashboard-model";
import type { SceneObservation } from "./Plot";
import { plannedLoadRows } from "./load-trend";
import { CHART_REGIONS } from "./chart-theme";

const Plot = lazy(() => import("./Plot"));
const phases: Record<string, string> = {
  not_started: "等待调度起点提交",
  ramp: "爬坡",
  hold: "保持",
  drain: "排空",
  finished: "已结束",
  clock_not_observed: "时钟未记录",
};
const headline = [
  ["ttft", "p50"],
  ["ttft", "p95"],
  ["tpot", "p50"],
  ["itl", "p99"],
  ["e2e", "p95"],
  ["workload_rps", "value"],
  ["workload_completion", "value"],
];

function metricCell(rows: Row[], metric: string, statistic: string) {
  const row = rows.find(
    (item) => item.metric === metric && item.statistic === statistic,
  );
  if (!row) return "尚未提交";
  if (row.availability !== "available")
    return reasonLabel(text(row.unavailable_reason));
  const value = numeric(row.value);
  return value === null
    ? "不可用"
    : `${formatResultNumber(value)} ${text(row.unit)}`;
}

export default function LoadSchedule({
  id,
  trials,
  selectedTrial,
  paused = false,
  observation,
  embedded = false,
}: {
  id: string;
  trials: Row[];
  selectedTrial?: string;
  paused?: boolean;
  observation?: SceneObservation;
  embedded?: boolean;
}) {
  const trial = selectedTrial
    ? trials.find((row) => row.trial_id === selectedTrial)
    : trials.length === 1
      ? trials[0]
      : undefined;
  const timing = objectRow(trial?.load_schedule);
  const profile = objectRow(timing.profile);
  const trialId = trial ? text(trial.trial_id) : undefined;
  const start = numeric(timing.start_ms),
    end = numeric(timing.hold_end_ms);
  const query = (metric: string) =>
    trialId && start !== null && end !== null
      ? path(id, "series", {
          trial: trialId,
          from: start - 10000,
          to: end,
          metric,
          statistics: "value",
        })
      : null;
  const active = useRead(query("actual_in_flight_concurrency"));
  const before = useRead(query("pre_output_concurrency"));
  const after = useRead(query("output_concurrency"));
  const offered = useRead(query("offered_rps"));
  const admitted = useRead(query("admitted_rps"));
  const completed = useRead(query("completed_rps"));
  const sessionRate = useRead(
    profile.target_session_rate == null ? null : query("actual_session_rate"),
  );
  const full = useRead(
    trialId && timing.hold_s != null
      ? path(id, "metrics", { trial: trialId, window: "overall" })
      : null,
  );
  const hold = useRead(
    trialId && timing.hold_s != null
      ? path(id, "metrics", { trial: trialId, window: "hold" })
      : null,
  );
  if (timing.hold_s == null) return null;

  const ramp = numeric(timing.ramp_up_s) ?? 0;
  const holding = numeric(timing.hold_s) ?? 0;
  const targetC = numeric(profile.target_concurrency);
  const targetR = numeric(profile.target_request_rate);
  const targetSessionR = numeric(profile.target_session_rate);
  const elapsed = numeric(timing.elapsed_s);
  const holdStart = numeric(timing.hold_start_ms);
  const duration = ramp + holding;
  const progress =
    elapsed === null ? null : Math.min(duration, Math.max(0, elapsed));
  const stage = text(timing.stage);
  const finished = stage === "finished";
  const latestActive = [...(active.data?.items ?? [])]
    .sort((a, b) => (numeric(b.time) ?? 0) - (numeric(a.time) ?? 0))
    .find(
      (row) => row.availability === "available" && numeric(row.value) !== null,
    );
  const actual = numeric(latestActive?.value);
  const observedTime = numeric(latestActive?.time);
  const currentTarget = numeric(
    targetC !== null ? timing.planned_concurrency : timing.planned_request_rate,
  );
  const targetLabel = targetC !== null ? "并发" : "到达率";
  const targetUnit = targetC !== null ? "请求" : "req/s";
  const phaseLabel = phases[stage] ?? stage;
  const chartObservation =
    observation && start !== null && end !== null
      ? {
          ...observation,
          from: Math.min(observation.from, start),
          to: Math.max(observation.to, end),
        }
      : observation;
  const timeRegions =
    start !== null && holdStart !== null && end !== null
      ? [
          ...(ramp > 0
            ? [
                {
                  from: start,
                  to: holdStart,
                  label: `爬坡 · ${ramp} 秒`,
                  color: CHART_REGIONS.ramp,
                },
              ]
            : []),
          {
            from: holdStart,
            to: end,
            label: `保持 · ${holding} 秒`,
            color: CHART_REGIONS.hold,
          },
        ]
      : undefined;
  const observedRows = (rows: Row[] = []) =>
    rows.map((row) => ({
      ...row,
      time: Math.max(start ?? 0, numeric(row.time) ?? 0),
      series: metricLabel(text(row.metric)),
      statistic: undefined,
    }));
  const planned = trial ? plannedLoadRows(trial) : [];
  const pressure = [
    ...planned.filter((row) => row.unit === "requests"),
    ...observedRows(active.data?.items),
    ...observedRows(before.data?.items),
    ...observedRows(after.data?.items),
  ];
  const rates = [
    ...planned.filter((row) => row.unit === "req/s"),
    ...observedRows(offered.data?.items),
    ...observedRows(admitted.data?.items),
    ...observedRows(completed.data?.items),
  ];
  const cohorts = objectRow(objectRow(timing.window_cohorts).hold);
  const errors = [
    active,
    before,
    after,
    offered,
    admitted,
    completed,
    sessionRate,
    full,
    hold,
  ].filter((r) => r.error);
  const Statistics = embedded ? "div" : "details";
  return (
    <section className="result-load-schedule" aria-label="爬坡与保持负载">
      {!embedded && (
        <>
          <header>
            <h2>爬坡与保持负载</h2>
            <p>
              {text(trial?.name)} · 计划阶段：
              <strong className="load-stage" data-stage={stage}>
                {phaseLabel}
              </strong>
              {paused && " · 已暂停更新"}
            </p>
          </header>
          <div className="load-summary" aria-label="当前负载进度">
            <div>
              <span>
                {finished ? "停止时" : stage === "drain" ? "排空前" : "当前"}
                计划
                {targetLabel}
              </span>
              <strong>
                {currentTarget === null
                  ? "尚未取得"
                  : formatResultNumber(currentTarget)}{" "}
                {currentTarget !== null && <small>{targetUnit}</small>}
              </strong>
              <span>
                终点目标{" "}
                {targetC === null && targetR === null
                  ? "未配置"
                  : formatResultNumber((targetC ?? targetR)!)}{" "}
                {targetUnit}
              </span>
            </div>
            <div>
              <span>最近已提交平均并发</span>
              <strong>
                {actual === null ? "尚未取得" : formatResultNumber(actual)}{" "}
                {actual !== null && <small>请求</small>}
              </strong>
              <span>10 秒桶平均 · 可能回填</span>
              {observedTime !== null && (
                <span>
                  采样起点 {new Date(observedTime).toISOString().slice(11, 19)}{" "}
                  UTC
                </span>
              )}
            </div>
            <div>
              <span>{finished ? "停止发压位置" : "计划进度"}</span>
              <strong>
                {progress === null
                  ? "尚未取得"
                  : `${Math.round(progress * 10) / 10} / ${formatResultNumber(duration)}`}{" "}
                {progress !== null && <small>秒</small>}
              </strong>
              <span>
                {finished
                  ? timing.hold_completed
                    ? "完整保持已确认"
                    : "保持未完整覆盖"
                  : "从已记录的调度起点计算"}
              </span>
            </div>
          </div>
        </>
      )}
      <p className="muted">
        虚线为目标计划；实测为 10 秒桶平均，可能回填。
        {observation &&
          "竖线标记最近完整实测桶，当前计划由调度时钟计算，二者时刻可能不同。"}
        {paused
          ? "已暂停自动更新。"
          : finished
            ? "结果已保存。"
            : "页面约每 5 秒更新。"}
      </p>
      {errors.length > 0 && (
        <p role="status">部分负载数据读取失败，保留上次结果；请刷新。</p>
      )}
      {start === null ? (
        <p role="status">
          真实调度起点或时钟尚未提交，暂不对齐计划与实际曲线。
        </p>
      ) : (
        <ChartBoundary>
          <Suspense fallback={<p role="status">正在加载负载曲线…</p>}>
            <Plot
              rows={pressure}
              title="请求在途与目标并发"
              identity={`${id}-${trialId}-load-pressure`}
              height={260}
              observation={chartObservation}
              timeRegions={timeRegions}
            />
            <Plot
              rows={rates}
              title="目标到达与实际 offer / 准入 / 完成速率"
              identity={`${id}-${trialId}-load-rates`}
              height={260}
              observation={chartObservation}
              timeRegions={timeRegions}
            />
            {targetSessionR !== null && (
              <Plot
                rows={[
                  ...planned.filter((row) => row.unit === "sessions/s"),
                  ...observedRows(sessionRate.data?.items),
                ]}
                title="Session 目标到达与实际到达间隔速率"
                identity={`${id}-${trialId}-load-sessions`}
                height={260}
                observation={chartObservation}
                timeRegions={timeRegions}
              />
            )}
          </Suspense>
        </ChartBoundary>
      )}
      <Statistics className="load-details">
        {!embedded && <summary>保持统计与测量口径</summary>}
        <p>
          爬坡 {ramp} 秒 → 保持 {holding} 秒 → 排空。保持完成：
          {timing.hold_completed ? "是" : "尚未确认"}；已观测保持{" "}
          {text(timing.hold_observed_duration_s)} 秒； 排空{" "}
          {text(timing.drain_duration_ms)} ms。
        </p>
        <p>
          结束原因：
          {timing.termination_reason
            ? reasonLabel(text(timing.termination_reason))
            : "尚未结束"}
          。
          {holdStart !== null &&
            end !== null &&
            `保持边界：${new Date(holdStart).toISOString()} → ${new Date(end).toISOString()}。`}
        </p>
        <p className="muted">
          实际曲线使用已提交的最终 Turn
          与在途事实。首输出前包含排队与网络，不代表 GPU prefill。 精确 hold
          指标单独聚合，曲线框选不重算。计划进度不代表实际负载已经达标。
        </p>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>指标</th>
                <th>全程 overall</th>
                <th>目标保持 hold</th>
              </tr>
            </thead>
            <tbody>
              {headline.map(([metric, stat]) => (
                <tr key={`${metric}-${stat}`}>
                  <th>
                    {metricLabel(metric)} {stat === "value" ? "" : stat}
                  </th>
                  <td>{metricCell(full.data?.items ?? [], metric, stat)}</td>
                  <td>{metricCell(hold.data?.items ?? [], metric, stat)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p>
          保持窗口跨界：带入完成 {text(cohorts.carry_in_completions)}；带出完成{" "}
          {text(cohorts.carry_out_completions)}； 已 offer、排空时才准入{" "}
          {text(cohorts.deferred_admissions)}。
        </p>
      </Statistics>
    </section>
  );
}
