import { useEffect, useMemo, useRef, useState } from "react";
import { numeric, path, text, useRead, type Row } from "./api";
import type { ScenePlayhead } from "./Plot";
import "./scene-playback.css";

const EMPTY: Row[] = [];
const METRICS = ["actual_in_flight_concurrency", "workload_completion"];
const utc = (time: number) => new Date(time).toISOString().slice(11, 19);
const value = (row?: Row) =>
  row?.availability === "available" ? numeric(row.value) : null;
const shown = (number: number | null) =>
  number === null
    ? "—"
    : number.toLocaleString("en-US", { maximumFractionDigits: 2 });

function useMotionPreference() {
  const [reduced, setReduced] = useState(
    () =>
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false,
  );
  useEffect(() => {
    const media = window.matchMedia?.("(prefers-reduced-motion: reduce)");
    if (!media) return;
    const change = () => setReduced(media.matches);
    media.addEventListener("change", change);
    return () => media.removeEventListener("change", change);
  }, []);
  return reduced;
}

export function useScenePlayback({
  id,
  params,
  active,
  scopeLabels = {},
}: {
  id: string;
  params: URLSearchParams;
  active: boolean;
  scopeLabels?: Record<string, string>;
}) {
  const ref = useRef<HTMLElement>(null);
  const [visible, setVisible] = useState(false);
  const [foreground, setForeground] = useState(!document.hidden);
  const reduced = useMotionPreference();
  const [playing, setPlaying] = useState(!reduced);
  const [overview, setOverview] = useState(reduced && !active);
  const [speed, setSpeed] = useState(8);
  const [position, setPosition] = useState<number | null>(null);
  const trial = params.get("trial") || undefined;
  const from = params.get("from") || undefined;
  const to = params.get("to") || undefined;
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
  useEffect(() => {
    setPosition(null);
    setPlaying(!reduced);
    setOverview(reduced && !active);
  }, [scope, active, reduced]);

  const enabled = visible && foreground;
  const concurrency = useRead(
    enabled
      ? path(id, "series", {
          trial,
          from,
          to,
          metric: METRICS[0],
          statistics: "value",
        })
      : null,
    enabled,
  );
  const output = useRead(
    enabled
      ? path(id, "series", {
          trial,
          from,
          to,
          metric: METRICS[1],
          statistics: "value",
        })
      : null,
    enabled,
  );
  const concurrencyRows = concurrency.data?.items ?? EMPTY;
  const outputRows = output.data?.items ?? EMPTY;
  const rows = useMemo(
    () =>
      [...concurrencyRows, ...outputRows].filter(
        (row) => numeric(row.time) !== null && numeric(row.end_time) !== null,
      ),
    [concurrencyRows, outputRows],
  );
  const bounds = useMemo(() => {
    if (!rows.length) return null;
    const start = Math.max(
      Math.min(...rows.map((row) => Number(row.time))),
      from && Number.isFinite(Number(from)) ? Number(from) : -Infinity,
    );
    const end = Math.min(
      Math.max(...rows.map((row) => Number(row.end_time))),
      to && Number.isFinite(Number(to)) ? Number(to) : Infinity,
    );
    return end > start ? { start, end } : null;
  }, [rows, from, to]);
  const liveEnd = useMemo(() => {
    if (!bounds) return null;
    const completed = concurrencyRows.filter(
      (row) =>
        row.unavailable_reason !== "bucket_in_progress" &&
        numeric(row.time) !== null &&
        numeric(row.end_time) !== null &&
        Number(row.time) < bounds.end &&
        Number(row.end_time) > bounds.start,
    );
    return completed.length
      ? Math.min(
          bounds.end,
          Math.max(...completed.map((row) => Number(row.end_time))),
        )
      : null;
  }, [bounds, concurrencyRows]);
  const cursorReady = !!bounds && (!active || liveEnd !== null);
  const stale = !!concurrency.error || !!output.error;
  const at = bounds
    ? Math.min(
        bounds.end - 1,
        Math.max(
          bounds.start,
          position ?? (active && liveEnd !== null ? liveEnd - 1 : bounds.start),
        ),
      )
    : 0;

  useEffect(() => {
    if (active && playing && !stale && liveEnd !== null)
      setPosition(liveEnd - 1);
  }, [active, playing, stale, liveEnd]);

  useEffect(() => {
    if (!bounds || !playing || overview || active || !enabled || stale) return;
    let previous = performance.now();
    const timer = window.setInterval(() => {
      const now = performance.now();
      const delta = Math.min(now - previous, 500) * speed;
      previous = now;
      setPosition((current) => {
        const next = (current ?? bounds.start) + delta;
        return next >= bounds.end ? bounds.start : next;
      });
    }, 200);
    return () => window.clearInterval(timer);
  }, [bounds, playing, overview, active, enabled, stale, speed]);

  const peak = useMemo(() => {
    const samples = concurrencyRows
      .map((row) => value(row))
      .filter((sample): sample is number => sample !== null);
    return samples.length ? Math.max(...samples) : null;
  }, [concurrencyRows]);
  const frames = useMemo(() => {
    const groups = new Map<string, { concurrency?: Row; output?: Row }>();
    if (!cursorReady) return [];
    for (const row of rows) {
      if (Number(row.time) > at || Number(row.end_time) <= at) continue;
      const key = text(row.scope_id);
      const frame = groups.get(key) ?? {};
      if (row.metric === METRICS[0]) frame.concurrency = row;
      if (row.metric === METRICS[1]) frame.output = row;
      groups.set(key, frame);
    }
    return [...groups].map(([key, frame]) => ({ key, ...frame, peak }));
  }, [rows, peak, at, cursorReady]);
  const moving =
    cursorReady && playing && enabled && !stale && !overview && !reduced;
  const playhead: ScenePlayhead | undefined =
    bounds && cursorReady && !overview
      ? {
          mode: active ? "live" : "replay",
          at,
          from: bounds.start,
          to: bounds.end,
          playing: moving,
        }
      : undefined;
  const pause = () => {
    setPosition(at);
    setOverview(false);
    setPlaying(overview || !playing);
  };

  const panel = (
    <section
      className="scene-traffic"
      aria-label="并发与输出动态"
      data-moving={moving}
    >
      <header className="traffic-heading">
        <strong>
          <span className="traffic-signal" /> TRAFFIC / 并发流
        </strong>
        <span className={active ? "traffic-live" : "traffic-replay"}>
          {active ? "实时采样" : overview ? "历史完整曲线" : "历史回放"}
          {!active && !overview && ` · ${speed}× · 循环`}
          {!playing && !overview && " · 已暂停"}
        </span>
        <span className="traffic-sampling">
          {active ? "最近完整的 10 秒桶" : "已保存的 10 秒桶"}
        </span>
        <details className="traffic-help">
          <summary>动画口径</summary>
          <p>
            光轨密度表达本轮并发桶均值相对所选范围最大桶均值的强弱，光点不对应单个请求或
            token。
            并发来自时间加权均值；输出吞吐按成功响应完成时间归桶。回放仅移动查看时间，不重算统计。
            实时动画跟随最近完整桶，未结束桶仍保留在曲线中；不同轮次分别显示，缺失桶保持未知。
          </p>
        </details>
      </header>
      <div className="traffic-frames">
        {frames.length ? (
          frames.map((frame) => {
            const inFlight = value(frame.concurrency);
            const throughput = value(frame.output);
            const lanes =
              inFlight !== null && frame.peak !== null && frame.peak > 0
                ? Math.ceil(Math.min(1, inFlight / frame.peak) * 16)
                : 0;
            return (
              <div
                className="traffic-frame"
                key={frame.key}
                data-scope={frame.key}
              >
                <div className="traffic-stat">
                  <span>
                    {scopeLabels[frame.key] ?? frame.key} · 平均在途并发
                  </span>
                  <strong
                    key={String(frame.concurrency?.time) + String(inFlight)}
                  >
                    {shown(inFlight)}
                  </strong>
                  <small>requests · 桶均值</small>
                </div>
                <div
                  className="traffic-channel"
                  aria-label="并发负载强度示意"
                  data-available={inFlight !== null}
                >
                  <div className="traffic-stream" aria-hidden="true">
                    {Array.from({ length: 16 }, (_, index) => (
                      <span key={index} className={index < lanes ? "lit" : ""}>
                        <i style={{ animationDelay: `${-index * 80}ms` }} />
                      </span>
                    ))}
                  </div>
                  <div className="traffic-scale">
                    <span>
                      {inFlight === null
                        ? "当前桶未知"
                        : inFlight === 0
                          ? "当前桶无在途负载"
                          : "并发负载流"}
                    </span>
                    <span>范围最大桶均值 {shown(frame.peak)}</span>
                  </div>
                </div>
                <div className="traffic-stat traffic-output">
                  <span>完成响应的输出吞吐</span>
                  <strong key={String(frame.output?.time) + String(throughput)}>
                    {shown(throughput)}
                  </strong>
                  <small>tok/s · 完成时间归桶</small>
                </div>
              </div>
            );
          })
        ) : (
          <div className="traffic-empty">
            {concurrency.isPending || output.isPending
              ? "正在读取已采集的负载…"
              : active && !cursorReady
                ? "等待首个完整统计桶"
                : "此时刻没有已提交的时间桶"}
          </div>
        )}
      </div>
      <div className="traffic-controls">
        <button onClick={pause} disabled={!cursorReady}>
          {active
            ? playing
              ? "Ⅱ 暂停跟随"
              : "▶ 跟随最新"
            : playing && !overview
              ? "Ⅱ 暂停回放"
              : "▶ 播放回放"}
        </button>
        {!active && (
          <>
            <select
              aria-label="回放速度"
              value={speed}
              onChange={(event) => setSpeed(Number(event.target.value))}
            >
              {[1, 2, 4, 8, 16, 32].map((item) => (
                <option key={item} value={item}>
                  {item}×
                </option>
              ))}
            </select>
            <input
              type="range"
              aria-label="历史回放进度"
              min={bounds?.start ?? 0}
              max={bounds ? bounds.end - 1 : 1}
              step={200}
              value={at}
              disabled={!bounds}
              aria-valuetext={bounds ? utc(at) + " UTC" : "没有样本"}
              onChange={(event) => {
                setPosition(Number(event.target.value));
                setOverview(false);
                setPlaying(false);
              }}
            />
            <button
              className="traffic-overview"
              aria-pressed={overview}
              onClick={() => {
                setPosition(bounds ? bounds.end - 1 : null);
                setOverview(true);
                setPlaying(false);
              }}
            >
              完整曲线
            </button>
          </>
        )}
        <time>{cursorReady ? utc(at) + " UTC" : "—"}</time>
        {stale && (
          <span className="traffic-stale" role="status">
            更新失败 · 动画暂停
          </span>
        )}
        {active && !stale && (
          <span className="traffic-sampling">
            跟随最近完整桶 · 未结束桶保留未知
          </span>
        )}
      </div>
    </section>
  );
  return { ref, playhead, panel };
}
