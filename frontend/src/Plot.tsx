import { memo, useCallback, useLayoutEffect, useMemo, useRef } from "react";
import type { Config, Data, Layout, PlotRelayoutEvent } from "plotly.js";
import { numeric, plotTime, text, type Row } from "./api";
import Graph from "./PlotlyGraph";
import { CHART_THEME } from "./chart-theme";
import {
  metricLabel,
  reasonLabel,
  stateLabel,
  statisticLabel,
  windowLabel,
} from "./labels";

export interface ScenePlayhead {
  mode: "live" | "replay";
  at: number;
  from: number;
  to: number;
  playing: boolean;
}

const StableGraph = memo(Graph);
const GRAPH_STYLE = {
  width: "100%",
  fontVariantNumeric: "tabular-nums",
} as const;

export default function Plot({
  rows,
  title,
  identity,
  onRange,
  comparison = false,
  scopeLabels,
  chartType = "line",
  height = 300,
  playhead,
  timeRegions,
}: {
  rows: Row[];
  title: string;
  identity: string;
  comparison?: boolean;
  chartType?: "line" | "bar";
  height?: number;
  scopeLabels?: Record<string, string>;
  onRange?: (from: number, to: number) => void;
  playhead?: ScenePlayhead;
  timeRegions?: { from: number; to: number; label: string; color: string }[];
}) {
  const from = playhead?.from;
  const to = playhead?.to;
  const regionPosition = timeRegions ? playhead?.at : undefined;
  const hasPlayhead = !!playhead;
  const hasValues = useMemo(
    () =>
      comparison
        ? rows.some(
            (row) =>
              numeric(row.baseline) !== null || numeric(row.candidate) !== null,
          )
        : rows.some(
            (row) =>
              row.availability === "available" &&
              numeric(row.time) !== null &&
              numeric(row.value) !== null,
          ),
    [rows, comparison],
  );
  const { traces, layout, singleTime } = useMemo(() => {
    const traces: Data[] = [];
    const observed = rows.filter(
      (row) =>
        row.availability === "available" &&
        numeric(row.time) !== null &&
        numeric(row.value) !== null,
    );
    const singleTime =
      !comparison &&
      new Set(observed.map((row) => numeric(row.time))).size === 1;
    const flatNonnegative =
      !comparison &&
      observed.length > 0 &&
      observed.every(
        (row) => numeric(row.value) === numeric(observed[0].value),
      ) &&
      numeric(observed[0].value)! >= 0;
    if (comparison) {
      for (const side of ["baseline", "candidate"])
        traces.push({
          type: "bar",
          name: side === "baseline" ? "基准结果" : "待比较结果",
          x: rows.map(
            (r) =>
              `${metricLabel(text(r.metric))} / ${statisticLabel(text(r.statistic))} [${windowLabel(text(r.window))}]`,
          ),
          y: rows.map((r) => numeric(r[side])),
          customdata: rows.map((r) => [
            text(r.unit),
            windowLabel(text(r.window)),
            stateLabel(r.decision),
          ]),
          hovertemplate:
            "%{y} %{customdata[0]}<br>%{customdata[1]} · %{customdata[2]}<extra>%{fullData.name}</extra>",
        });
    } else {
      const groups = new Map<string, Row[]>();
      for (const row of rows) {
        const key = text(row.series);
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key)!.push(row);
      }
      for (const [name, points] of groups)
        traces.push({
          ...(chartType === "bar"
            ? { type: "bar" as const }
            : {
                type: "scatter" as const,
                mode: "lines+markers" as const,
                connectgaps: false,
                line: {
                  dash:
                    points[0]?.series_kind === "planned"
                      ? ("dash" as const)
                      : ("solid" as const),
                },
              }),
          name:
            points[0]?.statistic != null
              ? `${points[0].statistic === "am" ? "Mean" : /^p\d+$/.test(text(points[0].statistic)) ? text(points[0].statistic).toUpperCase() : statisticLabel(text(points[0].statistic))} · ${scopeLabels?.[text(points[0].scope_id)] ?? text(points[0].scope_id)}`
              : name,
          x: points.map((r) => {
            const time = numeric(r.time);
            return time === null ? null : new Date(time).toISOString();
          }),
          y: points.map((r) =>
            r.availability === "available" ? numeric(r.value) : null,
          ),
          customdata: points.map((r) => [
            text(r.unit),
            text(r.basis),
            text(r.valid_sample_count),
            text(r.expected_sample_count),
            reasonLabel(r.reason ?? r.unavailable_reason),
            stateLabel(r.state),
          ]),
          hovertemplate:
            "%{x|%Y-%m-%d %H:%M:%S.%L} UTC<br>%{y} %{customdata[0]}<br>%{customdata[1]}<br>有效/期望 %{customdata[2]}/%{customdata[3]} · %{customdata[5]}<extra>%{fullData.name}</extra>",
        });
    }
    const legend =
      !comparison && height <= 200
        ? {
            ...CHART_THEME.legend,
            entrywidthmode: "fraction" as const,
            entrywidth: 0.5,
            maxheight: 48,
          }
        : CHART_THEME.legend;
    const layout: Partial<Layout> = {
      ...CHART_THEME,
      autosize: true,
      height,
      uirevision: identity,
      margin: { l: 60, r: 20, t: hasPlayhead ? 66 : 38, b: 50 },
      legend: timeRegions ? { ...legend, y: 1.16 } : legend,
      colorway: ["#72e996", "#a178ff", "#ee4f79", "#efd44d"],
      xaxis: comparison
        ? CHART_THEME.xaxis
        : {
            ...CHART_THEME.xaxis,
            type: "date",
            title: { text: "UTC" },
            ...(from !== undefined && to !== undefined
              ? {
                  range: [
                    new Date(from).toISOString(),
                    new Date(to).toISOString(),
                  ],
                }
              : singleTime
                ? {
                    range: [
                      new Date(numeric(observed[0].time)! - 5000).toISOString(),
                      new Date(numeric(observed[0].time)! + 5000).toISOString(),
                    ],
                  }
                : {}),
            tickformatstops: [
              { dtickrange: [null, 1000], value: "%H:%M:%S.%L" },
              { dtickrange: [1000, 60000], value: "%H:%M:%S" },
              { dtickrange: [60000, 86400000], value: "%H:%M<br>%m-%d" },
              { dtickrange: [86400000, null], value: "%Y-%m-%d" },
            ],
          },
      yaxis: {
        ...CHART_THEME.yaxis,
        title: { text: text(rows[0]?.unit) },
        ...(flatNonnegative ? { rangemode: "tozero" as const } : {}),
      },
      hovermode: "closest",
      barmode: "group",
      shapes: timeRegions?.map((region) => ({
        type: "rect",
        xref: "x",
        yref: "paper",
        x0: new Date(region.from).toISOString(),
        x1: new Date(region.to).toISOString(),
        y0: 0,
        y1: 1,
        fillcolor: region.color,
        line: { width: 0 },
        layer: "below",
      })),
      annotations: timeRegions?.map((region) => ({
        x: new Date((region.from + region.to) / 2).toISOString(),
        y: 1,
        xref: "x",
        yref: "paper",
        text: region.label,
        showarrow: false,
        yanchor: "bottom",
        font: { size: 11 },
      })),
    };
    if (regionPosition !== undefined) {
      layout.shapes?.push({
        type: "line",
        xref: "x",
        yref: "paper",
        x0: new Date(regionPosition).toISOString(),
        x1: new Date(regionPosition).toISOString(),
        y0: 0,
        y1: 1,
        line: { color: "#72e996", width: 1.5 },
        layer: "above",
      });
    }
    return { traces, layout, singleTime };
  }, [
    rows,
    identity,
    comparison,
    scopeLabels,
    chartType,
    height,
    from,
    to,
    hasPlayhead,
    timeRegions,
    regionPosition,
  ]);
  const config = useMemo<Partial<Config>>(
    () => ({
      responsive: true,
      displaylogo: false,
      modeBarButtons: [
        ["toImage"],
        ["zoom2d", "pan2d", "select2d", "lasso2d"],
        ["zoomIn2d", "zoomOut2d", "autoScale2d", "resetScale2d"],
      ],
      toImageButtonOptions: {
        filename: title + "-" + identity,
        format: "png",
      },
    }),
    [title, identity],
  );
  const rangeCallback = useRef(onRange);
  useLayoutEffect(() => {
    rangeCallback.current = onRange;
  }, [onRange]);
  // Keep the listener installed by Plotly current without rebuilding the figure.
  const relayout = useCallback((event: PlotRelayoutEvent) => {
    const bounds = "xaxis.range" in event ? event["xaxis.range"] : undefined;
    const from = Array.isArray(bounds) ? bounds[0] : event["xaxis.range[0]"];
    const to = Array.isArray(bounds) ? bounds[1] : event["xaxis.range[1]"];
    if (rangeCallback.current && from != null && to != null) {
      const a = plotTime(from);
      const b = plotTime(to);
      if (Number.isFinite(a) && Number.isFinite(b))
        rangeCallback.current(Math.floor(a), Math.ceil(b));
    }
  }, []);
  if (!hasValues) {
    const reasons = [
      ...new Set(
        rows
          .map((row) => row.reason ?? row.unavailable_reason)
          .filter((reason): reason is string => typeof reason === "string"),
      ),
    ];
    return (
      <div className="plot empty" aria-label={title} role="status">
        <p>
          {rows.length
            ? "此指标没有可用数值。"
            : "所选时段内还没有这项指标的数据。"}
        </p>
        {reasons.length > 0 && (
          <p title={reasons.join(" · ")}>
            {reasons.map(reasonLabel).join(" · ")}
          </p>
        )}
      </div>
    );
  }
  return (
    <div className="plot" role="group" aria-label={title}>
      {singleTime && !playhead && (
        <p className="plot-context">仅有一个采样时刻，暂时无法观察趋势。</p>
      )}
      <div className="plot-figure">
        <StableGraph
          data={traces}
          layout={layout}
          config={config}
          useResizeHandler
          style={GRAPH_STYLE}
          onRelayout={relayout}
        />
        {playhead && !timeRegions && playhead.to > playhead.from && (
          <div className="plot-cursor-track" aria-hidden="true">
            <div
              className="plot-time-cursor"
              data-playing={playhead.playing}
              data-mode={playhead.mode}
              style={{
                transform: `translateX(${Math.max(0, Math.min(1, (playhead.at - playhead.from) / (playhead.to - playhead.from))) * 100}%)`,
              }}
            />
          </div>
        )}
      </div>
    </div>
  );
}
