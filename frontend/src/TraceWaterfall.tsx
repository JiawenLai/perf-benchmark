import { useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { stateLabel } from "./labels";
import "./trace-waterfall.css";

export type TraceInterval = {
  id: string;
  turn_id: string;
  attempt: number;
  phase:
    | "first_output_wait"
    | "output_receive"
    | "protocol_finish"
    | "response"
    | "no_output"
    | "output_interval"
    | "output_unobserved";
  label: string;
  start: number;
  end: number;
  duration_ms: number;
  request: string;
  status: string;
  source: "diagnostic_trace" | "client_observed";
};

type AttemptGroup = {
  key: string;
  attempt: number;
  items: TraceInterval[];
  begin: number;
  finish: number;
};
type TimelineRow =
  | { key: string; kind: "attempt"; group: AttemptGroup }
  | { key: string; kind: "interval"; item: TraceInterval; group: AttemptGroup };

const ROW_HEIGHT = 38;
const MAX_HEIGHT = 360;
const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 3 });
const milliseconds = (value: number) => `${number.format(value)} ms`;
const sourceLabel = (source: TraceInterval["source"]) =>
  source === "diagnostic_trace" ? "诊断 Trace 事件" : "客户端接收观测";
const hasTime = (item: TraceInterval) =>
  Number.isFinite(item.start) &&
  Number.isFinite(item.end) &&
  item.end >= item.start;

export default function TraceWaterfall({ items }: { items: TraceInterval[] }) {
  const helpId = useId();
  const viewport = useRef<HTMLDivElement>(null);
  const buttons = useRef(new Map<string, HTMLButtonElement>());
  const pendingFocus = useRef<string | null>(null);
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const { groups, begin, finish, byId } = useMemo(() => {
    const attempts = new Map<string, AttemptGroup>();
    const byId = new Map<string, TraceInterval>();
    let begin = Infinity;
    let finish = -Infinity;
    for (const item of items) {
      const key = `${item.turn_id}:${item.attempt}`;
      let group = attempts.get(key);
      if (!group) {
        group = {
          key,
          attempt: item.attempt,
          items: [],
          begin: Infinity,
          finish: -Infinity,
        };
        attempts.set(key, group);
      }
      group.items.push(item);
      byId.set(item.id, item);
      if (hasTime(item)) {
        group.begin = Math.min(group.begin, item.start);
        group.finish = Math.max(group.finish, item.end);
        begin = Math.min(begin, item.start);
        finish = Math.max(finish, item.end);
      }
    }
    return {
      groups: [...attempts.values()],
      begin: Number.isFinite(begin) ? begin : 0,
      finish: Number.isFinite(finish) ? finish : 0,
      byId,
    };
  }, [items]);
  const span = finish - begin;
  const rows = useMemo(() => {
    const rows: TimelineRow[] = [];
    for (const group of groups) {
      rows.push({ key: `attempt:${group.key}`, kind: "attempt", group });
      if (!collapsed.has(group.key))
        for (const item of group.items)
          rows.push({
            key: `interval:${item.id}`,
            kind: "interval",
            group,
            item,
          });
    }
    return rows;
  }, [groups, collapsed]);
  const height = Math.min(MAX_HEIGHT, rows.length * ROW_HEIGHT);
  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => viewport.current,
    estimateSize: () => ROW_HEIGHT,
    getItemKey: (index) => rows[index].key,
    overscan: 6,
    initialRect: { width: 740, height },
  });
  const selected = selectedId ? byId.get(selectedId) : undefined;

  function toggle(group: AttemptGroup, open = collapsed.has(group.key)) {
    setCollapsed((previous) => {
      const next = new Set(previous);
      if (open) next.delete(group.key);
      else next.add(group.key);
      return next;
    });
  }

  function navigate(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const row = rows[index];
    if (
      row.kind === "attempt" &&
      ["ArrowLeft", "ArrowRight"].includes(event.key)
    ) {
      event.preventDefault();
      toggle(row.group, event.key === "ArrowRight");
      return;
    }
    const next =
      event.key === "ArrowDown"
        ? Math.min(rows.length - 1, index + 1)
        : event.key === "ArrowUp"
          ? Math.max(0, index - 1)
          : event.key === "Home"
            ? 0
            : event.key === "End"
              ? rows.length - 1
              : null;
    if (next === null) return;
    event.preventDefault();
    const target = rows[next];
    pendingFocus.current = target.key;
    if (target.kind === "interval") setSelectedId(target.item.id);
    virtualizer.scrollToIndex(next, { align: "auto" });
    const mounted = buttons.current.get(target.key);
    if (mounted) {
      pendingFocus.current = null;
      mounted.focus({ preventScroll: true });
    }
  }

  function position(start: number, end: number) {
    return {
      left: `${span > 0 ? ((start - begin) / span) * 100 : 0}%`,
      width: `${span > 0 ? ((end - start) / span) * 100 : 0}%`,
    };
  }

  return (
    <div className="trace-waterfall">
      <div className="trace-waterfall-summary">
        <span>
          {groups.length} 个 Attempt · {items.length.toLocaleString("zh-CN")}{" "}
          个区间
        </span>
        <span>时间跨度 {milliseconds(span)}</span>
      </div>
      <div className="trace-waterfall-scroll">
        <div className="trace-waterfall-canvas">
          <div
            className="trace-waterfall-axis"
            aria-label="相对首个区间的时间刻度"
            style={{
              paddingRight: viewport.current
                ? viewport.current.offsetWidth - viewport.current.clientWidth
                : 0,
            }}
          >
            <span>执行区间</span>
            <div className="trace-waterfall-ticks">
              {[0, 0.25, 0.5, 0.75, 1].map((fraction) => (
                <span key={fraction} style={{ left: `${fraction * 100}%` }}>
                  {milliseconds(span * fraction)}
                </span>
              ))}
            </div>
          </div>
          <div
            ref={viewport}
            className="trace-waterfall-viewport"
            data-testid="trace-waterfall-viewport"
            style={{ height }}
            role="list"
            aria-label="客户端终态区间"
            aria-describedby={helpId}
          >
            <div
              className="trace-waterfall-rows"
              style={{ height: virtualizer.getTotalSize() }}
            >
              {virtualizer.getVirtualItems().map((virtualRow) => {
                const row = rows[virtualRow.index];
                const item = row.kind === "interval" ? row.item : undefined;
                const isSelected =
                  item?.id === selected?.id && item !== undefined;
                const valid = item
                  ? hasTime(item)
                  : Number.isFinite(row.group.begin);
                const start = item?.start ?? row.group.begin;
                const end = item?.end ?? row.group.finish;
                return (
                  <div
                    key={row.key}
                    role="listitem"
                    aria-setsize={rows.length}
                    aria-posinset={virtualRow.index + 1}
                    className={`trace-waterfall-row trace-waterfall-${row.kind}`}
                    style={{
                      height: virtualRow.size,
                      transform: `translateY(${virtualRow.start}px)`,
                    }}
                    data-testid="trace-waterfall-row"
                    data-selected={isSelected || undefined}
                    data-interval-id={item?.id}
                  >
                    <button
                      ref={(button) => {
                        if (button) {
                          buttons.current.set(row.key, button);
                          if (pendingFocus.current === row.key) {
                            pendingFocus.current = null;
                            button.focus({ preventScroll: true });
                          }
                        } else buttons.current.delete(row.key);
                      }}
                      className="trace-waterfall-row-button"
                      aria-expanded={
                        row.kind === "attempt"
                          ? !collapsed.has(row.group.key)
                          : undefined
                      }
                      aria-pressed={item ? isSelected : undefined}
                      aria-label={
                        item
                          ? `查看 Attempt ${item.attempt} · ${item.label}`
                          : `Attempt ${row.group.attempt} · ${row.group.items.length} 个区间`
                      }
                      title={
                        item
                          ? `${item.label} · ${milliseconds(item.duration_ms)} · ${stateLabel(item.status)} · ${sourceLabel(item.source)}`
                          : row.group.items[0].request
                      }
                      onClick={() =>
                        item ? setSelectedId(item.id) : toggle(row.group)
                      }
                      onKeyDown={(event) => navigate(event, virtualRow.index)}
                    >
                      <span className="trace-waterfall-name">
                        <span
                          className="trace-waterfall-glyph"
                          aria-hidden="true"
                        >
                          {item
                            ? "└"
                            : collapsed.has(row.group.key)
                              ? "▸"
                              : "▾"}
                        </span>
                        <span>
                          {item ? item.label : `Attempt ${row.group.attempt}`}
                        </span>
                        {item &&
                          (item.status === "failed" ||
                            item.status === "cancelled") && (
                            <span
                              className="trace-waterfall-status"
                              data-status={item.status}
                              aria-label={stateLabel(item.status)}
                            >
                              {item.status === "failed" ? "!" : "−"}
                            </span>
                          )}
                        {!item && <small>{row.group.items.length}</small>}
                      </span>
                      <span
                        className="trace-waterfall-track"
                        aria-hidden="true"
                      >
                        {valid && end > start && (
                          <span
                            className={`trace-waterfall-bar trace-phase-${item?.phase ?? "attempt"}`}
                            style={position(start, end)}
                          />
                        )}
                        {valid && end === start && (
                          <span
                            className="trace-waterfall-instant"
                            style={{ left: position(start, end).left }}
                          />
                        )}
                        <span className="trace-waterfall-row-duration">
                          {valid
                            ? milliseconds(item?.duration_ms ?? end - start)
                            : "时间未记录"}
                        </span>
                      </span>
                    </button>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </div>
      <div className="trace-waterfall-legend" aria-label="区间图例">
        <span>
          <i className="trace-phase-first_output_wait" />
          首输出等待
        </span>
        <span>
          <i className="trace-phase-output_receive" />
          客户端输出接收
        </span>
        <span>
          <i className="trace-phase-output_interval" />
          诊断事件间隔
        </span>
        <span>
          <i className="trace-phase-output_unobserved" />
          输出细节未取得
        </span>
        <span>
          <i className="trace-phase-protocol_finish" />
          协议收尾
        </span>
        <span>
          <i className="trace-phase-response" />
          完整响应
        </span>
        <span>
          <i className="trace-phase-no_output" />
          未观测到输出
        </span>
      </div>
      <p className="trace-waterfall-help" id={helpId}>
        选择区间查看证据；方向键浏览，左右键展开或收起
        Attempt。时间轴按已提交的起止事实显示。
      </p>
      {selected ? (
        <section className="trace-waterfall-detail" aria-label="选中区间详情">
          <header>
            <strong>{selected.label}</strong>
            <span>{stateLabel(selected.status)}</span>
            <button
              aria-label="关闭区间详情"
              onClick={() => setSelectedId(null)}
            >
              ×
            </button>
          </header>
          <p>
            {selected.request} · Attempt {selected.attempt}
          </p>
          <dl>
            <div>
              <dt>相对开始</dt>
              <dd>
                {hasTime(selected)
                  ? `+${milliseconds(selected.start - begin)}`
                  : "时间未记录"}
              </dd>
            </div>
            <div>
              <dt>相对结束</dt>
              <dd>
                {hasTime(selected)
                  ? `+${milliseconds(selected.end - begin)}`
                  : "时间未记录"}
              </dd>
            </div>
            <div>
              <dt>区间耗时</dt>
              <dd>{milliseconds(selected.duration_ms)}</dd>
            </div>
            <div>
              <dt>证据来源</dt>
              <dd>{sourceLabel(selected.source)}</dd>
            </div>
          </dl>
          <p className="trace-waterfall-detail-note">
            {selected.phase === "output_unobserved"
              ? "此段输出细节未取得，不代表请求或输出丢失。"
              : selected.source === "diagnostic_trace"
                ? "诊断输出事件间隔不等同于逐 token ITL，也不表示 GPU 执行阶段。"
                : "客户端观测区间不直接表示服务端排队、GPU prefill 或 decode。"}
          </p>
        </section>
      ) : (
        <p className="trace-waterfall-selection">
          选择一个区间，查看时间与证据来源。
        </p>
      )}
    </div>
  );
}
