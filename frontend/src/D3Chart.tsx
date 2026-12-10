import { useEffect, useId, useMemo, useRef, useState } from "react";
import {
  bisectCenter,
  bisectLeft,
  bisectRight,
  line,
  pointer,
  scaleLinear,
  scalePoint,
  select,
  utcFormat,
  zoom,
  zoomIdentity,
} from "d3";
import type { ZoomBehavior } from "d3";
import { notify } from "./operation-feedback";
import {
  formatChartNumber,
  numericDomain,
  pointAvailable,
  samplesByX,
  type ChartPoint,
  type ChartRange,
  type ChartSeries,
} from "./chart-model";
import "./d3-chart.css";

export interface D3ChartProps {
  series: ChartSeries[];
  title: string;
  identity: string;
  xLabel?: string;
  yLabel?: string;
  xType?: "number" | "time" | "category";
  height?: number;
  stacked?: boolean;
  range?: ChartRange;
  cursor?: number | null;
  selected?: string;
  onCursor?: (x: number | null) => void;
  onRange?: (from: number, to: number) => void;
  onSelect?: (point: ChartPoint) => void;
  regions?: { from: number; to: number; label: string; color: string }[];
  tools?: boolean;
}

/** React owns the SVG; D3 owns scales, paths and gesture interpretation. */
export default function D3Chart(props: D3ChartProps) {
  return <ChartCanvas key={props.identity} {...props} />;
}

function ChartCanvas({
  series,
  title,
  xLabel = "",
  yLabel = "",
  xType = "number",
  height = 280,
  stacked = false,
  range,
  cursor,
  selected,
  onCursor,
  onRange,
  onSelect,
  regions,
  tools = true,
}: D3ChartProps) {
  const host = useRef<HTMLDivElement>(null);
  const svg = useRef<SVGSVGElement>(null);
  const surface = useRef<SVGRectElement>(null);
  const zoomer = useRef<ZoomBehavior<SVGRectElement, unknown> | null>(null);
  const callbacks = useRef({ onCursor, onRange, onSelect });
  callbacks.current = { onCursor, onRange, onSelect };
  const [width, setWidth] = useState(640);
  const [hidden, setHidden] = useState<string[]>([]);
  const [view, setView] = useState<ChartRange | null>(null);
  const [hover, setHover] = useState<number | string | null>(null);
  const [focusedPoint, setFocusedPoint] = useState(-1);
  const clip = useId().replaceAll(":", "");
  useEffect(() => {
    const element = host.current;
    if (!element) return;
    const resize = () => {
      if (element.clientWidth) setWidth(element.clientWidth);
    };
    resize();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(resize);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  const visible = useMemo(
    () => series.filter((s) => !hidden.includes(s.id)),
    [series, hidden],
  );
  const all = useMemo(() => visible.flatMap((s) => s.points), [visible]);
  const samples = useMemo(() => samplesByX(visible), [visible]);
  const numericSamples = useMemo(
    () =>
      [...samples.keys()]
        .filter((value): value is number => typeof value === "number")
        .sort((a, b) => a - b),
    [samples],
  );
  const left = 60,
    right = 18,
    top = 20,
    bottom = 52;
  const w = Math.max(100, width - left - right),
    h = Math.max(60, height - top - bottom);
  const categories =
    xType === "category"
      ? [...new Set(all.filter((p) => p.x !== null).map((p) => String(p.x)))]
      : [];
  const full = useMemo(
    () => numericDomain(numericSamples, xType === "time"),
    [numericSamples, xType],
  );
  const bounds = view ?? range ?? full;
  const linear = scaleLinear().domain(bounds).range([0, w]);
  const category = scalePoint().domain(categories).range([0, w]).padding(0.5);
  const x = (p: ChartPoint) =>
    xType === "category" ? (category(String(p.x)) ?? 0) : linear(Number(p.x));
  const firstVisible = bisectLeft(numericSamples, bounds[0]);
  const afterLastVisible = bisectRight(numericSamples, bounds[1]);
  const sampleAt = (px: number) => {
    if (xType === "category") {
      const index = Math.max(
        0,
        Math.min(categories.length - 1, Math.floor(px / category.step())),
      );
      return categories[index];
    }
    if (firstVisible === afterLastVisible) return;
    return numericSamples[
      bisectCenter(
        numericSamples,
        linear.invert(px),
        firstVisible,
        afterLastVisible,
      )
    ];
  };
  const seriesColor = (s: ChartSeries) =>
    s.color ?? `var(--chart-${(series.indexOf(s) % 4) + 1})`;
  const totals = new Map<string, number>();
  if (stacked)
    for (const p of all)
      if (pointAvailable(p))
        totals.set(String(p.x), (totals.get(String(p.x)) ?? 0) + p.y!);
  const ys = stacked
    ? [...totals.values()]
    : all.filter(pointAvailable).map((p) => p.y!);
  const y = scaleLinear()
    .domain([
      ys.reduce((min, value) => Math.min(min, value), 0),
      ys.reduce((max, value) => Math.max(max, value), 0) || 1,
    ])
    .nice(4)
    .range([h, 0]);
  const xTicks =
    xType === "category"
      ? categories
      : linear.ticks(Math.max(2, Math.floor(w / 110)));
  const formatX = (value: number | string) =>
    xType === "time"
      ? utcFormat(
          bounds[1] - bounds[0] < 86400000 ? "%H:%M:%S" : "%m-%d %H:%M",
        )(new Date(Number(value)))
      : typeof value === "number"
        ? formatChartNumber(value)
        : value;
  const hovered = hover ?? cursor ?? null;
  const hoverX = hovered === null ? null : x({ x: hovered, y: 0 });
  const activePoints =
    hovered !== null && hoverX !== null && hoverX >= 0 && hoverX <= w
      ? (samples.get(hovered) ?? [])
      : [];
  const commonLabel = activePoints.every(
    ({ point }) => point.label === activePoints[0]?.point.label,
  )
    ? activePoints[0]?.point.label
    : undefined;
  const sharedDetails = (activePoints[0]?.point.detail ?? []).filter(
    (detail) =>
      detail &&
      activePoints.every(({ point }) => point.detail?.includes(detail)),
  );
  const tooltipAnchor = left + (hoverX ?? 0);
  const tooltipOnLeft = tooltipAnchor > width / 2;
  const tooltipInset = Math.max(
    8,
    Math.min(
      (tooltipOnLeft ? width - tooltipAnchor : tooltipAnchor) + 12,
      width - 240,
    ),
  );
  const showSample = (value: number | string | null) => {
    setHover(value);
    callbacks.current.onCursor?.(typeof value === "number" ? value : null);
  };
  const clearSample = () => {
    setFocusedPoint(-1);
    showSample(null);
  };
  useEffect(() => {
    setView(null);
  }, [range?.[0], range?.[1]]);
  const commitRange = (next: ChartRange | null) => {
    setView(next);
    if (next) callbacks.current.onRange?.(...next);
    else callbacks.current.onRange?.(...full);
  };
  const domainRef = useRef({ full, w });
  domainRef.current = { full, w };
  useEffect(() => {
    if (!surface.current || xType === "category") return;
    const el = select(surface.current);
    const base = scaleLinear().domain(domainRef.current.full).range([0, w]);
    const behavior = zoom<SVGRectElement, unknown>()
      .extent([
        [0, 0],
        [w, h],
      ])
      .scaleExtent([1, 100])
      .filter((event) =>
        event.type !== "wheel" ? !event.button : event.shiftKey,
      )
      .on("zoom", (event) => {
        if (!event.sourceEvent) return;
        const d = event.transform.rescaleX(base).domain() as ChartRange;
        setView(d);
      })
      .on("end", (event) => {
        if (!event.sourceEvent) return;
        callbacks.current.onRange?.(
          ...(event.transform.rescaleX(base).domain() as ChartRange),
        );
      });
    zoomer.current = behavior;
    el.call(behavior).on("dblclick.zoom", null);
    return () => {
      el.on(".zoom", null);
    };
  }, [w, h, xType, full[0], full[1]]);
  useEffect(() => {
    if (!surface.current || !zoomer.current || xType === "category") return;
    const scale = (full[1] - full[0]) / (bounds[1] - bounds[0]);
    const offset = (-(bounds[0] - full[0]) / (full[1] - full[0])) * w * scale;
    select(surface.current).call(
      zoomer.current.transform,
      zoomIdentity.translate(offset, 0).scale(scale),
    );
  }, [w, h, xType, full[0], full[1], bounds[0], bounds[1]]);
  const selectPoint = (point?: ChartPoint) => {
    if (!point || !callbacks.current.onSelect) return;
    clearSample();
    callbacks.current.onSelect(point);
  };
  const positions = all
    .filter(
      (p) =>
        pointAvailable(p) &&
        (typeof p.x !== "number" ||
          xType === "category" ||
          (p.x >= bounds[0] && p.x <= bounds[1])),
    )
    .sort((a, b) =>
      typeof a.x === "number" && typeof b.x === "number" ? a.x - b.x : 0,
    );
  const exportSvg = () => {
    let url: string | undefined;
    try {
      if (!svg.current) throw new Error("Chart is not ready");
      const clone = svg.current.cloneNode(true) as SVGSVGElement;
      const originals = [svg.current, ...svg.current.querySelectorAll("*")];
      const copies = [clone, ...clone.querySelectorAll("*")];
      originals.forEach((element, i) => {
        const style = getComputedStyle(element);
        for (const name of [
          "fill",
          "stroke",
          "stroke-width",
          "font-family",
          "font-size",
          "font-weight",
        ])
          copies[i].setAttribute(name, style.getPropertyValue(name));
      });
      clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
      clone.setAttribute("height", String(height + 28 + visible.length * 20));
      const label = document.createElementNS(
        "http://www.w3.org/2000/svg",
        "text",
      );
      label.setAttribute("x", "16");
      label.setAttribute("y", String(height + 20));
      label.setAttribute("fill", getComputedStyle(host.current!).color);
      label.setAttribute("font-size", "12");
      label.textContent = title;
      clone.append(label);
      visible.forEach((s, i) => {
        const text = label.cloneNode() as SVGTextElement;
        text.setAttribute("x", "40");
        text.setAttribute("y", String(height + 40 + i * 20));
        text.textContent = s.label;
        const marker = document.createElementNS(
          "http://www.w3.org/2000/svg",
          "line",
        );
        const swatch =
          host.current?.querySelectorAll(".d3-legend span")[series.indexOf(s)];
        marker.setAttribute("x1", "16");
        marker.setAttribute("x2", "32");
        marker.setAttribute("y1", String(height + 36 + i * 20));
        marker.setAttribute("y2", String(height + 36 + i * 20));
        marker.setAttribute(
          "stroke",
          swatch ? getComputedStyle(swatch).backgroundColor : "currentColor",
        );
        marker.setAttribute("stroke-width", "2");
        if (s.dashed) marker.setAttribute("stroke-dasharray", "5 4");
        clone.append(marker);
        clone.append(text);
      });
      url = URL.createObjectURL(
        new Blob([new XMLSerializer().serializeToString(clone)], {
          type: "image/svg+xml",
        }),
      );
      const a = document.createElement("a");
      a.href = url;
      a.download = title + ".svg";
      a.click();
      notify.success("已发起SVG下载");
    } catch {
      notify.error("SVG导出失败", {
        description:
          "请在当前图表中重新点击导出；若仍无法下载，请检查浏览器的下载权限。",
      });
    } finally {
      if (url) {
        const downloadUrl = url;
        setTimeout(() => URL.revokeObjectURL(downloadUrl), 1000);
      }
    }
  };
  const barSeries = visible.filter((s) => s.kind === "bar");
  const barWidth = Math.min(
    36,
    ((w /
      Math.max(
        categories.length,
        all.length / Math.max(visible.length, 1),
        1,
      )) *
      0.7) /
      (stacked ? 1 : Math.max(barSeries.length, 1)),
  );
  const sums = new Map<string, number>();
  return (
    <div
      ref={host}
      className="d3-chart"
      data-series-count={visible.length}
      data-x-type={xType}
    >
      <div className="d3-chart-bar">
        <div className="d3-legend" aria-label={title + "图例"}>
          {series.map((s) => (
            <button
              key={s.id}
              type="button"
              aria-label={`显示系列：${s.label}`}
              aria-pressed={!hidden.includes(s.id)}
              onClick={() =>
                setHidden(
                  hidden.includes(s.id)
                    ? hidden.filter((id) => id !== s.id)
                    : [...hidden, s.id],
                )
              }
            >
              <span style={{ background: seriesColor(s) }} />
              {s.label}
            </button>
          ))}
        </div>
        {tools && (
          <div
            className="d3-tools"
            role="group"
            aria-label={title + "图表工具"}
          >
            {xType !== "category" && (
              <>
                <button
                  type="button"
                  aria-label="放大"
                  onClick={() => {
                    const mid = (bounds[0] + bounds[1]) / 2,
                      delta = (bounds[1] - bounds[0]) / 4;
                    commitRange([mid - delta, mid + delta]);
                  }}
                >
                  ＋
                </button>
                <button
                  type="button"
                  aria-label="缩小"
                  onClick={() => {
                    const mid = (bounds[0] + bounds[1]) / 2,
                      delta = bounds[1] - bounds[0];
                    commitRange([mid - delta, mid + delta]);
                  }}
                >
                  −
                </button>
                <button
                  type="button"
                  onClick={() => {
                    if (surface.current && zoomer.current)
                      select(surface.current).call(
                        zoomer.current.transform,
                        zoomIdentity,
                      );
                    commitRange(null);
                  }}
                >
                  重置视图
                </button>
              </>
            )}
            <button type="button" onClick={exportSvg}>
              导出 SVG
            </button>
          </div>
        )}
      </div>
      <div
        className="d3-canvas"
        role="application"
        aria-label={title + "图表"}
        tabIndex={0}
        data-domain={JSON.stringify(bounds)}
        onBlur={() => {
          if (focusedPoint >= 0) clearSample();
        }}
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            clearSample();
            return;
          }
          if (!positions.length) return;
          const index = focusedPoint;
          if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
            event.preventDefault();
            const nextIndex = Math.max(
              0,
              Math.min(
                positions.length - 1,
                index + (event.key === "ArrowRight" ? 1 : -1),
              ),
            );
            const next = positions[nextIndex].x!;
            setFocusedPoint(nextIndex);
            showSample(next);
          } else if (event.key === "Enter" && hover !== null) {
            event.preventDefault();
            selectPoint(
              positions[focusedPoint] ??
                activePoints.find(({ point }) => pointAvailable(point))?.point,
            );
          }
        }}
      >
        <svg
          ref={svg}
          width={width}
          height={height}
          aria-label={title}
          role="img"
        >
          <title>{title}</title>
          <desc>
            {xLabel}；{yLabel}。方向键查看数据，回车选择，Escape 关闭提示。
          </desc>
          <defs>
            <clipPath id={clip}>
              <rect width={w} height={h} />
            </clipPath>
          </defs>
          <g transform={`translate(${left},${top})`}>
            {y.ticks(4).map((t) => (
              <g key={t} transform={`translate(0,${y(t)})`}>
                <line className="d3-grid" x2={w} />
                <text className="d3-tick" x={-10} dy="0.32em" textAnchor="end">
                  {formatChartNumber(t)}
                </text>
              </g>
            ))}
            {xTicks.map((t) => (
              <text
                className="d3-tick"
                key={t}
                x={x({ x: t, y: 0 })}
                y={h + 19}
                textAnchor="middle"
              >
                {formatX(t).length > 24
                  ? formatX(t).slice(0, 22) + "…"
                  : formatX(t)}
                <title>{formatX(t)}</title>
              </text>
            ))}
            <text
              className="d3-axis-title"
              x={w / 2}
              y={h + 42}
              textAnchor="middle"
            >
              {xLabel}
            </text>
            <text
              className="d3-axis-title"
              transform={`translate(-43,${h / 2}) rotate(-90)`}
              textAnchor="middle"
            >
              {yLabel}
            </text>
            <g clipPath={`url(#${clip})`}>
              {regions?.map((r, i) => (
                <g key={i}>
                  <rect
                    x={linear(r.from)}
                    width={Math.max(0, linear(r.to) - linear(r.from))}
                    height={h}
                    fill={r.color}
                  />
                  <text
                    className="d3-tick"
                    x={linear((r.from + r.to) / 2)}
                    y={12}
                    textAnchor="middle"
                  >
                    {r.label}
                  </text>
                </g>
              ))}
              {visible.map((s) => {
                const color = seriesColor(s);
                const path = line<ChartPoint>()
                  .defined(pointAvailable)
                  .x(x)
                  .y((p) => y(p.y!));
                const markers = s.points.filter(
                  (p, j) =>
                    pointAvailable(p) &&
                    ((s.kind ?? "line") !== "line" ||
                      s.points.length <= 150 ||
                      j === 0 ||
                      j === s.points.length - 1 ||
                      !pointAvailable(s.points[j - 1]) ||
                      !pointAvailable(s.points[j + 1]) ||
                      !!(selected && selected === p.id)),
                );
                return (
                  <g key={s.id} data-series={s.id}>
                    {(s.kind ?? "line") === "line" && (
                      <path
                        className="d3-line"
                        d={path(s.points) ?? undefined}
                        fill="none"
                        stroke={color}
                        strokeWidth={2}
                        strokeDasharray={s.dashed ? "5 4" : undefined}
                      />
                    )}
                    {markers.map((p, j) => {
                      if (s.kind === "bar") {
                        const key = String(p.x),
                          base = stacked ? (sums.get(key) ?? 0) : 0;
                        const isSelected = !!selected && selected === p.id;
                        sums.set(key, base + p.y!);
                        const xPos =
                          x(p) -
                          barWidth * (stacked ? 0.5 : barSeries.length / 2) +
                          (stacked ? 0 : barSeries.indexOf(s) * barWidth);
                        return (
                          <rect
                            key={j}
                            className="d3-point"
                            data-point-id={p.id}
                            data-point-y={p.y}
                            x={xPos}
                            y={Math.min(y(base), y(base + p.y!))}
                            width={Math.max(1, barWidth - 2)}
                            height={Math.max(
                              p.y === 0 ? 1 : 0,
                              Math.abs(y(base) - y(base + p.y!)),
                            )}
                            fill={color}
                            opacity={!selected || isSelected ? 1 : 0.48}
                            stroke={isSelected ? "var(--chart-ink)" : undefined}
                            strokeWidth={isSelected ? 2 : 0}
                            aria-current={isSelected ? "true" : undefined}
                          >
                            <title>
                              {p.label} {s.label}: {p.y} {yLabel}
                              {isSelected ? " · 已选中" : ""}
                            </title>
                          </rect>
                        );
                      }
                      return (
                        <circle
                          key={j}
                          className="d3-point"
                          data-point-id={p.id}
                          data-point-y={p.y}
                          cx={x(p)}
                          cy={y(p.y!)}
                          r={
                            selected && selected === p.id
                              ? 6
                              : all.length > 150
                                ? 1.5
                                : 3.5
                          }
                          fill={color}
                          stroke="var(--chart-surface)"
                          strokeWidth={1.5}
                        >
                          <title>
                            {p.label} {s.label}: {p.y} {yLabel}
                          </title>
                        </circle>
                      );
                    })}
                  </g>
                );
              })}
              {hoverX !== null && (
                <line className="d3-cursor" x1={hoverX} x2={hoverX} y2={h} />
              )}
            </g>
            {activePoints.map(({ series: s, point }, i) =>
              s.kind !== "bar" && pointAvailable(point) ? (
                <circle
                  key={`${s.id}:${i}`}
                  className="d3-hover-point"
                  cx={x(point)}
                  cy={y(point.y!)}
                  r={4.5}
                  fill={seriesColor(s)}
                />
              ) : null,
            )}
            <rect
              ref={surface}
              className="d3-interaction"
              width={w}
              height={h}
              fill="transparent"
              onDoubleClick={() => commitRange(null)}
              onPointerMove={(event) => {
                const [px] = pointer(event.nativeEvent, event.currentTarget);
                setFocusedPoint(-1);
                showSample(sampleAt(px) ?? null);
              }}
              onPointerLeave={clearSample}
              onClick={(event) => {
                if (!onSelect) return;
                const [px, py] = pointer(
                  event.nativeEvent,
                  event.currentTarget,
                );
                const value = sampleAt(px);
                if (value === undefined) return;
                const candidates = (samples.get(value) ?? [])
                  .filter(({ point }) => pointAvailable(point))
                  .sort(
                    (a, b) =>
                      Math.abs(y(a.point.y!) - py) -
                      Math.abs(y(b.point.y!) - py),
                  );
                selectPoint(candidates[0]?.point);
              }}
            />
          </g>
        </svg>
        {hover !== null && activePoints.length > 0 && (
          <div
            role="tooltip"
            className="d3-tooltip"
            style={{
              [tooltipOnLeft ? "right" : "left"]: tooltipInset,
              top: top + 8,
              maxWidth: `min(20rem, calc(100% - ${tooltipInset + 8}px))`,
            }}
          >
            <div className="d3-tooltip-header">
              <strong>
                {xType === "time" && commonLabel
                  ? commonLabel
                  : [xLabel, formatX(hover)].filter(Boolean).join(" · ")}
              </strong>
              {commonLabel &&
                xType !== "time" &&
                commonLabel !== formatX(hover) && <small>{commonLabel}</small>}
            </div>
            {activePoints.map(({ series: s, point: p }, i) => (
              <div className="d3-tooltip-row" key={`${s.id}:${p.id ?? i}`}>
                <span
                  aria-hidden="true"
                  className="d3-tooltip-swatch"
                  style={{ background: seriesColor(s) }}
                />
                <span>
                  {s.label}
                  {p.label && p.label !== commonLabel && (
                    <small>{p.label}</small>
                  )}
                </span>
                <b title={p.valueText}>
                  {pointAvailable(p)
                    ? [formatChartNumber(p.y!), yLabel]
                        .filter(Boolean)
                        .join(" ")
                    : "不可用"}
                </b>
                {p.detail
                  ?.filter(
                    (detail) => detail && !sharedDetails.includes(detail),
                  )
                  .map((detail) => (
                    <small className="d3-tooltip-detail" key={detail}>
                      {detail}
                    </small>
                  ))}
              </div>
            ))}
            {sharedDetails.length > 0 && (
              <small className="d3-tooltip-context">
                {sharedDetails.join(" · ")}
              </small>
            )}
          </div>
        )}
      </div>
      {!all.some(pointAvailable) && (
        <p className="d3-empty" role="status">
          当前范围没有可绘制的数据
        </p>
      )}
    </div>
  );
}
