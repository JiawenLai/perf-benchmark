import { useMemo } from "react";
import { numeric, text, type Row } from "./api";
import D3Chart from "./D3Chart";
import { statisticStyle, type ChartSeries } from "./chart-model";
import {
  metricLabel,
  reasonLabel,
  statisticLabel,
  windowLabel,
} from "./labels";

export interface SceneObservation {
  at: number;
  from: number;
  to: number;
}
export default function Plot({
  rows,
  title,
  identity,
  onRange,
  comparison = false,
  scopeLabels,
  chartType = "line",
  height = 260,
  observation,
  timeRegions,
  onCursor,
  cursor,
}: {
  rows: Row[];
  title: string;
  identity: string;
  comparison?: boolean;
  chartType?: "line" | "bar";
  height?: number;
  scopeLabels?: Record<string, string>;
  onRange?: (from: number, to: number) => void;
  observation?: SceneObservation;
  onCursor?: (at: number | null) => void;
  cursor?: number | null;
  timeRegions?: { from: number; to: number; label: string; color: string }[];
}) {
  const series = useMemo<ChartSeries[]>(() => {
    if (comparison)
      return ["baseline", "candidate"].map((side) => ({
        id: side,
        label: side === "baseline" ? "基准结果" : "待比较结果",
        kind: "bar",
        points: rows.map((r) => ({
          x: `${metricLabel(text(r.metric))} / ${statisticLabel(text(r.statistic))} [${windowLabel(text(r.window))}]`,
          y: numeric(r[side]),
          detail: [text(r.unit)],
        })),
      }));
    const groups = new Map<string, Row[]>();
    rows.forEach((r) => {
      const key = text(r.series);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key)!.push(r);
    });
    return [...groups].map(([id, points]) => ({
      id,
      kind: chartType,
      label:
        points[0]?.statistic != null
          ? `${statisticLabel(text(points[0].statistic))} · ${scopeLabels?.[text(points[0].scope_id)] ?? text(points[0].scope_id)}`
          : id,
      ...statisticStyle(text(points[0]?.statistic)),
      dashed:
        points[0]?.series_kind === "planned" || points[0]?.statistic === "am",
      points: [...points]
        .sort((a, b) => (numeric(a.time) ?? 0) - (numeric(b.time) ?? 0))
        .map((r) => ({
          x: numeric(r.time),
          y: r.availability === "available" ? numeric(r.value) : null,
          valueText:
            typeof r.value_text === "string" ? r.value_text : undefined,
          label:
            numeric(r.time) !== null
              ? new Date(numeric(r.time)!).toISOString()
              : "未记录时间",
          detail: [
            text(r.basis),
            `有效/期望 ${text(r.valid_sample_count)}/${text(r.expected_sample_count)}`,
            reasonLabel(r.reason ?? r.unavailable_reason),
          ].filter(Boolean),
        })),
    }));
  }, [rows, comparison, scopeLabels, chartType]);
  const hasValues = series.some((s) =>
    s.points.some((p) => p.x !== null && p.y !== null),
  );
  if (!hasValues) {
    const reasons = [
      ...new Set(
        rows
          .map((r) => r.reason ?? r.unavailable_reason)
          .filter((r): r is string => typeof r === "string"),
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
  const single =
    !comparison &&
    new Set(
      series.flatMap((s) =>
        s.points.filter((p) => p.y !== null).map((p) => p.x),
      ),
    ).size === 1;
  return (
    <div className="plot" role="group" aria-label={title}>
      {single && !observation && (
        <p className="plot-context">仅有一个采样时刻，暂时无法观察趋势。</p>
      )}
      <D3Chart
        series={series}
        title={title}
        identity={identity}
        xType={comparison ? "category" : "time"}
        xLabel={comparison ? "指标" : "时间（UTC）"}
        yLabel={text(rows[0]?.unit)}
        height={height}
        range={observation ? [observation.from, observation.to] : undefined}
        cursor={cursor ?? observation?.at}
        onCursor={onCursor}
        onRange={
          onRange
            ? (from, to) =>
                onRange(
                  Math.max(0, Math.floor(from)),
                  Math.max(1, Math.ceil(to)),
                )
            : undefined
        }
        regions={timeRegions}
      />
    </div>
  );
}
