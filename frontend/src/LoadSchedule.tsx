import { lazy, Suspense } from "react";
import { numeric, path, text, useRead, type Row } from "./api";
import { ChartBoundary } from "./components";
import { metricLabel, reasonLabel } from "./labels";
import { formatResultNumber, objectRow } from "./result-dashboard-model";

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
}: {
  id: string;
  trials: Row[];
  selectedTrial?: string;
  paused?: boolean;
}) {
  const trial = selectedTrial
    ? trials.find((row) => row.trial_id === selectedTrial)
    : (trials.find((row) => row.status === "running" && row.load_schedule) ??
      trials.find((row) => row.load_schedule));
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
  const position = numeric(timing.position_ms);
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
  const playhead =
    start !== null && end !== null && position !== null
      ? {
          from: start,
          to: end,
          at: position,
          playing: false,
          mode: finished ? ("replay" as const) : ("live" as const),
        }
      : undefined;
  const timeRegions =
    start !== null && holdStart !== null && end !== null
      ? [
          ...(ramp > 0
            ? [
                {
                  from: start,
                  to: holdStart,
                  label: `爬坡 · ${ramp} 秒`,
                  color: "rgba(239, 212, 77, 0.07)",
                },
              ]
            : []),
          {
            from: holdStart,
            to: end,
            label: `保持 · ${holding} 秒`,
            color: "rgba(114, 233, 150, 0.07)",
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
  const targetRows = (
    target: number,
    concurrency: boolean,
    unit?: string,
  ): Row[] => {
    if (start === null || end === null) return [];
    const steps = ramp > 0 ? Math.min(200, concurrency ? target - 1 : 100) : 0;
    const rows = Array.from({ length: steps + 1 }, (_, i) => {
      const elapsed = steps ? (ramp * i) / steps : 0;
      const value =
        ramp === 0
          ? target
          : concurrency
            ? 1 + Math.floor(((target - 1) * elapsed) / ramp)
            : (target * elapsed) / ramp;
      return {
        time: start + elapsed * 1000,
        value,
        series: "目标计划",
        series_kind: "planned",
        availability: "available",
        unit: unit ?? (concurrency ? "requests" : "req/s"),
        basis: "配置曲线，不代表实际施压量",
      };
    }).flatMap((row, i, samples) =>
      concurrency && i > 0
        ? [{ ...row, value: samples[i - 1].value }, row]
        : [row],
    );
    rows.push({
      time: end,
      value: target,
      series: "目标计划",
      series_kind: "planned",
      availability: "available",
      unit: unit ?? (concurrency ? "requests" : "req/s"),
      basis: "配置曲线，不代表实际施压量",
    });
    return rows;
  };
  const pressure = [
    ...(targetC === null ? [] : targetRows(targetC, true)),
    ...observedRows(active.data?.items),
    ...observedRows(before.data?.items),
    ...observedRows(after.data?.items),
  ];
  const rates = [
    ...(targetR === null ? [] : targetRows(targetR, false)),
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
  return (
    <section className="result-load-schedule" aria-label="爬坡与保持负载">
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
            {finished ? "停止时" : stage === "drain" ? "排空前" : "当前"}计划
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
              采样起点 {new Date(observedTime).toISOString().slice(11, 19)} UTC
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
      {progress !== null && duration > 0 && (
        <div
          className="load-progress"
          role="progressbar"
          aria-label="爬坡与保持进度"
          aria-valuemin={0}
          aria-valuemax={duration}
          aria-valuenow={progress}
          aria-valuetext={`${phaseLabel}，${formatResultNumber(progress)} / ${formatResultNumber(duration)} 秒`}
        >
          <div className="load-progress-phases">
            {ramp > 0 && (
              <span className="load-progress-ramp" style={{ flex: ramp }} />
            )}
            <span className="load-progress-hold" style={{ flex: holding }} />
          </div>
          <div
            className="load-progress-fill"
            style={{ width: `${(100 * progress) / duration}%` }}
          />
          <span
            className="load-progress-position"
            style={{ left: `${(100 * progress) / duration}%` }}
          />
        </div>
      )}
      <p className="muted">
        虚线为目标计划，竖线标记{finished ? "停止发压位置" : "当前计划位置"}
        ；实测为 10 秒桶平均，可能回填。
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
              playhead={playhead}
              timeRegions={timeRegions}
            />
            <Plot
              rows={rates}
              title="目标到达与实际 offer / 准入 / 完成速率"
              identity={`${id}-${trialId}-load-rates`}
              height={260}
              playhead={playhead}
              timeRegions={timeRegions}
            />
            {targetSessionR !== null && (
              <Plot
                rows={[
                  ...targetRows(targetSessionR, false, "sessions/s"),
                  ...observedRows(sessionRate.data?.items),
                ]}
                title="Session 目标到达与实际到达间隔速率"
                identity={`${id}-${trialId}-load-sessions`}
                height={260}
                playhead={playhead}
                timeRegions={timeRegions}
              />
            )}
          </Suspense>
        </ChartBoundary>
      )}
      <details className="load-details">
        <summary>保持统计与测量口径</summary>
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
      </details>
    </section>
  );
}
