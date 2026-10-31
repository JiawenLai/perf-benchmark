import { lazy, Suspense, useMemo, useState } from "react";
import { numeric, type Row } from "./api";
import { ChartBoundary } from "./components";
import { loadMoment } from "./load-story";
import { plannedLoadRows } from "./load-trend";
import type { SceneObservation } from "./Plot";

const Plot = lazy(() => import("./Plot"));

export interface TrafficFrame {
  key: string;
  concurrency?: Row;
  output?: Row;
  before?: Row;
  after?: Row;
  offered?: Row;
  sessionRate?: Row;
  completed?: Row;
}

const value = (row?: Row) =>
  row?.availability === "available" ? numeric(row.value) : null;
const shown = (n: number | null) =>
  n === null ? "—" : n.toLocaleString("en-US", { maximumFractionDigits: 2 });

export default function TrafficFrameView({
  frame,
  label,
  trial,
  active = false,
  phaseError,
  series,
  observation,
  range,
  onCursor,
  cursor,
  onRange,
}: {
  frame: TrafficFrame;
  label: string;
  trial?: Row;
  active?: boolean;
  phaseError: boolean;
  series?: Map<string, Row[]>;
  observation?: SceneObservation;
  range?: { from?: number; to?: number };
  onCursor?: (at: number | null) => void;
  cursor?: number | null;
  onRange?: (from: number, to: number) => void;
}) {
  const moment = loadMoment(trial);
  const [fullPlan, setFullPlan] = useState(false);
  const sessions = moment.unit === "sessions/s";
  const rate = moment.unit === "req/s" || sessions;
  const metric = sessions
    ? "actual_session_rate"
    : rate
      ? "offered_rps"
      : "actual_in_flight_concurrency";
  const measured = sessions
    ? frame.sessionRate
    : rate
      ? frame.offered
      : frame.concurrency;
  const amount = value(measured);
  const throughput = value(frame.output);
  const sampleTime = numeric(measured?.time);
  const planUnit =
    moment.unit === "requests"
      ? "并发"
      : moment.unit === "sessions/s"
        ? "Session/s"
        : "req/s";
  const from = observation?.from,
    to = observation?.to,
    rangeFrom = range?.from,
    rangeTo = range?.to,
    segmented = moment.duration !== null;
  const trend = useMemo(() => {
    const samples = series?.get(metric) ?? [];
    const rows: Row[] = [];
    let previousEnd: number | null = null;
    for (const row of samples) {
      const start = numeric(row.time),
        end = numeric(row.end_time);
      if (start === null || end === null || end <= start) continue;
      if (previousEnd !== null && start > previousEnd) {
        rows.push({
          time: previousEnd,
          value: null,
          availability: "unavailable",
          series: "实际负载 · 10 秒均值",
        });
      }
      // A bucket mean covers its whole recorded interval; gaps stay disconnected.
      const point = {
        ...row,
        series: "实际负载 · 10 秒均值",
        statistic: undefined,
      };
      rows.push(point, { ...point, time: end });
      previousEnd = end;
    }
    const plan = plannedLoadRows(
      trial ?? {},
      segmented
        ? rangeFrom
        : (rangeFrom ?? from ?? numeric(rows[0]?.time) ?? undefined),
      segmented ? rangeTo : (rangeTo ?? to ?? previousEnd ?? undefined),
    ).filter((row) => row.metric === metric);
    return {
      rows: [...rows, ...plan],
      start: numeric(plan[0]?.time),
      end: numeric(plan[plan.length - 1]?.time),
    };
  }, [series, metric, trial, from, to, rangeFrom, rangeTo, segmented]);
  // The observed interval does not shorten the nominal configured plan.
  const chartObservation =
    observation && fullPlan
      ? {
          ...observation,
          from: Math.min(observation.from, trend.start ?? observation.from),
          to: Math.max(observation.to, trend.end ?? observation.to),
        }
      : observation;
  const phases = [
    ["请求进入", frame.offered, "req/s"],
    ["首输出前", frame.before, "平均在途请求"],
    ["输出中", frame.after, "平均在途请求"],
    ["响应完成", frame.completed, "req/s"],
  ] as const;

  return (
    <article className="traffic-frame" data-scope={frame.key}>
      <header className="traffic-frame-heading">
        <strong>{label}</strong>
        <span className="traffic-stage" data-phase={moment.phase}>
          {moment.label}
        </span>
      </header>
      <div className="traffic-measured">
        <div className="traffic-stat">
          <span>
            {sessions
              ? "实际 Session 到达率"
              : rate
                ? "实际到达率"
                : "平均在途并发"}
          </span>
          <div className="traffic-value">
            <strong key={amount}>{shown(amount)}</strong>
            <small>
              {sessions ? "sessions/s" : rate ? "req/s" : "requests"}
            </small>
          </div>
          <small>
            {amount === null
              ? "当前桶未知"
              : amount === 0
                ? "当前桶无负载"
                : "10 秒桶均值"}
            {active &&
              moment.currentTarget !== null &&
              ` · 当前计划 ${shown(moment.currentTarget)} ${planUnit}`}
            {moment.target !== null && ` · 目标 ${shown(moment.target)}`}
            {moment.currentTarget === null && " · 计划值未知"}
          </small>
        </div>
        <div className="traffic-stat traffic-output">
          <span>输出吞吐</span>
          <div className="traffic-value">
            <strong key={throughput}>{shown(throughput)}</strong>
            <small>tok/s</small>
          </div>
          <small>按响应完成时间归桶</small>
        </div>
      </div>
      <div className="traffic-trend">
        <button
          type="button"
          aria-pressed={fullPlan}
          onClick={() => setFullPlan(!fullPlan)}
        >
          {fullPlan ? "聚焦观测区间" : "查看完整计划"}
        </button>
        <ChartBoundary>
          <Suspense fallback={<p className="muted">正在读取负载趋势…</p>}>
            <Plot
              rows={trend.rows}
              title="目标与实际负载"
              identity={`load:${frame.key}`}
              height={200}
              observation={chartObservation}
              cursor={cursor}
              onCursor={onCursor}
              onRange={onRange}
            />
          </Suspense>
        </ChartBoundary>
      </div>
      <footer className="traffic-evidence">
        <span>
          {sampleTime === null
            ? "等待实测数据"
            : `实测采样 ${new Date(sampleTime).toISOString().slice(11, 19)} UTC · 10 秒桶`}
        </span>
        <span>
          {active
            ? "计划为当前值，实测为最近完整桶"
            : "完整时段 · 缺失数据保持断开"}
        </span>
      </footer>
      <details className="traffic-phase-details">
        <summary>请求阶段明细{phaseError && " · 部分数据读取失败"}</summary>
        <dl className="traffic-phase-values">
          {phases.map(([name, row, unit]) => (
            <div key={name}>
              <dt>{name}</dt>
              <dd>
                {shown(value(row))}
                <small>{value(row) === null ? "当前桶未知" : unit}</small>
              </dd>
            </div>
          ))}
        </dl>
        <p>首输出前包含网络与排队等待；这些是客户端可观测状态。</p>
      </details>
    </article>
  );
}
