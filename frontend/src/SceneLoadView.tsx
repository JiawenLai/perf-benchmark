import { useEffect, useMemo, useRef, useState } from "react";
import { numeric, path, text, useRead, type Row } from "./api";
import type { SceneObservation } from "./Plot";
import TrafficFrameView from "./TrafficFrame";
import { loadMoment } from "./load-story";
import "./scene-load-view.css";

const EMPTY: Row[] = [];
const CONCURRENCY = "actual_in_flight_concurrency";
const OUTPUT = "workload_completion";

export function useSceneLoadView({
  id,
  params,
  active,
  scopeLabels = {},
  trials = EMPTY,
  paused = false,
  cursor,
  onCursor,
  onRange,
}: {
  id: string;
  params: URLSearchParams;
  active: boolean;
  scopeLabels?: Record<string, string>;
  trials?: Row[];
  paused?: boolean;
  cursor?: number | null;
  onCursor?: (at: number | null) => void;
  onRange?: (from: number, to: number) => void;
}) {
  const ref = useRef<HTMLElement>(null);
  const [visible, setVisible] = useState(false);
  const [foreground, setForeground] = useState(!document.hidden);
  const trial = params.get("trial") || undefined;
  const from = params.get("from") || undefined;
  const to = params.get("to") || undefined;
  const rangeFrom = from ? (numeric(Number(from)) ?? undefined) : undefined;
  const rangeTo = to ? (numeric(Number(to)) ?? undefined) : undefined;
  const scope = [id, trial, from, to].join("|");

  useEffect(() => {
    if (!ref.current) return;
    const observer = new IntersectionObserver(
      (entries) => setVisible(entries.some((entry) => entry.isIntersecting)),
      { rootMargin: "160px" },
    );
    observer.observe(ref.current);
    const visibility = () => setForeground(!document.hidden);
    document.addEventListener("visibilitychange", visibility);
    return () => {
      observer.disconnect();
      document.removeEventListener("visibilitychange", visibility);
    };
  }, []);

  const enabled = visible && foreground;
  const seriesQuery = (metric: string) =>
    enabled
      ? path(id, "series", { trial, from, to, metric, statistics: "value" })
      : null;
  const concurrency = useRead(seriesQuery(CONCURRENCY), enabled);
  const output = useRead(seriesQuery(OUTPUT), enabled);
  const before = useRead(seriesQuery("pre_output_concurrency"), enabled);
  const after = useRead(seriesQuery("output_concurrency"), enabled);
  const offered = useRead(seriesQuery("offered_rps"), enabled);
  const completed = useRead(seriesQuery("completed_rps"), enabled);
  const needsSessionRate = useMemo(
    () =>
      trials.some(
        (item) =>
          (!trial || item.trial_id === trial) &&
          loadMoment(item).unit === "sessions/s",
      ),
    [trials, trial],
  );
  const sessionRate = useRead(
    needsSessionRate ? seriesQuery("actual_session_rate") : null,
    enabled && needsSessionRate,
  );
  const stale =
    !!concurrency.error ||
    !!output.error ||
    !!offered.error ||
    !!sessionRate.error;
  const pending =
    concurrency.isPending ||
    output.isPending ||
    before.isPending ||
    after.isPending ||
    offered.isPending ||
    completed.isPending ||
    (needsSessionRate && sessionRate.isPending);
  const incoming = {
    concurrencyRows: concurrency.data?.items ?? EMPTY,
    outputRows: output.data?.items ?? EMPTY,
    beforeRows: before.data?.items ?? EMPTY,
    afterRows: after.data?.items ?? EMPTY,
    offeredRows: offered.data?.items ?? EMPTY,
    completedRows: completed.data?.items ?? EMPTY,
    sessionRateRows: sessionRate.data?.items ?? EMPTY,
    trials,
  };
  const retained = useRef<{
    scope: string;
    pending: boolean;
    data: typeof incoming;
  } | null>(null);
  if (
    !retained.current ||
    retained.current.scope !== scope ||
    (enabled && !stale && (!paused || retained.current.pending))
  ) {
    retained.current = { scope, pending, data: incoming };
  }
  const {
    concurrencyRows,
    outputRows,
    beforeRows,
    afterRows,
    offeredRows,
    completedRows,
    sessionRateRows,
    trials: observedTrials,
  } = retained.current.data;

  const frameIndex = useMemo(() => {
    const groups = new Map<string, Map<string, Row[]>>();
    for (const row of [
      ...concurrencyRows,
      ...outputRows,
      ...beforeRows,
      ...afterRows,
      ...offeredRows,
      ...completedRows,
      ...sessionRateRows,
    ]) {
      const start = numeric(row.time),
        end = numeric(row.end_time);
      if (start === null || end === null || end <= start) continue;
      const key = text(row.scope_id),
        metric = text(row.metric);
      if (!groups.has(key)) groups.set(key, new Map());
      const group = groups.get(key)!;
      if (!group.has(metric)) group.set(metric, []);
      group.get(metric)!.push(row);
    }
    for (const group of groups.values())
      for (const samples of group.values())
        samples.sort((a, b) => Number(a.time) - Number(b.time));
    return groups;
  }, [
    concurrencyRows,
    outputRows,
    beforeRows,
    afterRows,
    offeredRows,
    completedRows,
    sessionRateRows,
  ]);

  const frames = useMemo(
    () =>
      [...frameIndex].map(([key, series]) => {
        // Only occupancy buckets identify unfinished intervals; rate buckets do not.
        const samples = series.get(CONCURRENCY) ?? EMPTY;
        let latest: Row | undefined;
        for (let index = samples.length - 1; index >= 0; index--) {
          const row = samples[index];
          if (
            row.unavailable_reason !== "bucket_in_progress" &&
            Number(row.time) < (rangeTo ?? Infinity) &&
            Number(row.end_time) > (rangeFrom ?? -Infinity)
          ) {
            latest = row;
            break;
          }
        }
        const at = latest
          ? Math.min(Number(latest.end_time), rangeTo ?? Infinity) - 1
          : null;
        const sampleAt = (rows: Row[] = []) => {
          if (at === null) return undefined;
          let low = 0,
            high = rows.length;
          while (low < high) {
            const middle = (low + high) >>> 1;
            if (Number(rows[middle].time) <= at) low = middle + 1;
            else high = middle;
          }
          const row = low ? rows[low - 1] : undefined;
          return row &&
            row.unavailable_reason !== "bucket_in_progress" &&
            at < Number(row.end_time)
            ? row
            : undefined;
        };
        return {
          key,
          concurrency: sampleAt(series.get(CONCURRENCY)),
          output: sampleAt(series.get(OUTPUT)),
          before: sampleAt(series.get("pre_output_concurrency")),
          after: sampleAt(series.get("output_concurrency")),
          offered: sampleAt(series.get("offered_rps")),
          completed: sampleAt(series.get("completed_rps")),
          sessionRate: sampleAt(series.get("actual_session_rate")),
        };
      }),
    [frameIndex, rangeFrom, rangeTo],
  );

  const observation = useMemo<SceneObservation | undefined>(() => {
    if (!active) return undefined;
    const rows = [...concurrencyRows, ...outputRows].filter(
      (row) => numeric(row.time) !== null && numeric(row.end_time) !== null,
    );
    const complete = rows.filter(
      (row) =>
        row.metric === CONCURRENCY &&
        row.unavailable_reason !== "bucket_in_progress",
    );
    if (!complete.length) return undefined;
    const start = Math.max(
      Math.min(...rows.map((row) => Number(row.time))),
      rangeFrom ?? -Infinity,
    );
    const end = Math.min(
      Math.max(...rows.map((row) => Number(row.end_time))),
      rangeTo ?? Infinity,
    );
    const at =
      Math.min(end, Math.max(...complete.map((row) => Number(row.end_time)))) -
      1;
    return end > start && at >= start
      ? { at, from: start, to: end }
      : undefined;
  }, [active, concurrencyRows, outputRows, rangeFrom, rangeTo]);

  const frameViews = [
    ...frames,
    ...observedTrials
      .filter(
        (item) =>
          item.status !== "pending" &&
          (!trial || item.trial_id === trial) &&
          !frames.some((frame) => frame.key === item.trial_id),
      )
      .map((item) => ({ key: text(item.trial_id) })),
  ];
  const panel = (
    <section
      className="scene-traffic"
      aria-label="负载与响应"
      data-state={active ? "live" : "complete"}
      data-animate={enabled && !paused && !stale}
    >
      <header className="traffic-heading">
        <div>
          <h2>负载与响应</h2>
          <p>看清实际负载是否跟上计划，以及响应输出的变化。</p>
        </div>
        <div className="traffic-mode">
          <strong>{active ? "实时 · 1×" : "完整曲线"}</strong>
          <span>
            {paused
              ? "页面更新已暂停"
              : active
                ? "跟随最近完整桶"
                : "数值为最近采样 · 非全程汇总"}
          </span>
        </div>
      </header>
      <div className="traffic-frames">
        {frameViews.length ? (
          frameViews.map((frame) => (
            <TrafficFrameView
              key={frame.key}
              frame={frame}
              label={scopeLabels[frame.key] ?? frame.key}
              trial={observedTrials.find((item) => item.trial_id === frame.key)}
              active={active}
              series={frameIndex.get(frame.key)}
              observation={
                observation && cursor != null
                  ? { ...observation, at: cursor }
                  : observation
              }
              cursor={cursor}
              onCursor={onCursor}
              onRange={onRange}
              range={{ from: rangeFrom, to: rangeTo }}
              phaseError={
                !!before.error ||
                !!after.error ||
                !!offered.error ||
                !!completed.error ||
                !!sessionRate.error
              }
            />
          ))
        ) : (
          <div className="traffic-empty">
            <strong>
              {active ? "正在等待首个完整统计桶" : "此时段没有负载样本"}
            </strong>
            <p>
              {concurrency.isPending || output.isPending
                ? "正在读取已采集的负载…"
                : "此时段没有已提交的时间桶"}
            </p>
            <span>计划进度不会替代实测负载。</span>
          </div>
        )}
      </div>
      {stale && (
        <p className="traffic-stale" role="status">
          更新失败 · 保留最近数据
        </p>
      )}
    </section>
  );
  return { ref, observation, panel };
}
