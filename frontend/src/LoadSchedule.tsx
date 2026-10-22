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
}: {
  id: string;
  trials: Row[];
  selectedTrial?: string;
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
          {phases[text(timing.stage)] ?? text(timing.stage)}
        </p>
      </header>
      <p>
        爬坡 {ramp} 秒 → 保持 {holding} 秒 → 排空。保持完成：
        {timing.hold_completed ? "是" : "尚未确认"}； 已观测保持{" "}
        {text(timing.hold_observed_duration_s)} 秒；排空{" "}
        {text(timing.drain_duration_ms)} ms。
      </p>
      <p>
        结束原因：
        {timing.termination_reason
          ? reasonLabel(text(timing.termination_reason))
          : "尚未结束"}
        。
        {numeric(timing.hold_start_ms) !== null &&
          `保持边界：${new Date(Number(timing.hold_start_ms)).toISOString()} → ${new Date(Number(end)).toISOString()}。`}
      </p>
      <p className="muted">
        实际曲线使用已提交的最终 Turn 与在途事实，按 10
        秒桶展示并可能回填。首输出前包含排队与网络；不代表 GPU prefill。 精确
        hold 指标单独聚合，曲线框选不重算。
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
            />
            <Plot
              rows={rates}
              title="目标到达与实际 offer / 准入 / 完成速率"
              identity={`${id}-${trialId}-load-rates`}
              height={260}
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
              />
            )}
          </Suspense>
        </ChartBoundary>
      )}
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
    </section>
  );
}
