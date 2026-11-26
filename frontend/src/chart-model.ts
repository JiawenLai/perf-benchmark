import { extent } from "d3";

const chartNumber = new Intl.NumberFormat("zh-CN", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

export const formatChartNumber = (value: number) => chartNumber.format(value);

export interface ChartPoint {
  x: number | string | null;
  y: number | null;
  valueText?: string;
  id?: string;
  label?: string;
  detail?: string[];
}
export interface ChartSeries {
  id: string;
  label: string;
  points: ChartPoint[];
  color?: string;
  kind?: "line" | "scatter" | "bar";
  dashed?: boolean;
}
export type ChartRange = [number, number];
export function numericDomain(values: number[], time = false): ChartRange {
  const [lo, hi] = extent(values.filter(Number.isFinite));
  if (lo === undefined || hi === undefined) return [0, 1];
  if (lo === hi) {
    const pad = time ? 5000 : Math.abs(lo) * 0.1 || 1;
    return [time || lo < 0 ? lo - pad : Math.max(0, lo - pad), hi + pad];
  }
  return [lo, hi];
}
export const pointAvailable = (p: ChartPoint) =>
  p.x !== null &&
  p.y !== null &&
  Number.isFinite(p.y) &&
  (typeof p.x !== "number" || Number.isFinite(p.x));

export function nearestPoints(series: ChartSeries[], x: number | string) {
  return series.flatMap((s) => {
    let best: ChartPoint[] = [];
    let distance = Infinity;
    for (const p of s.points) {
      if (p.x === null) continue;
      const d =
        typeof x === "number" && typeof p.x === "number"
          ? Math.abs(x - p.x)
          : p.x === x
            ? 0
            : Infinity;
      if (d < distance) {
        best = [p];
        distance = d;
      } else if (d === distance && Number.isFinite(d)) best.push(p);
    }
    return best.map((point) => ({ series: s, point }));
  });
}
export const statisticStyle = (s: string) => ({
  color: `var(--chart-${({ value: 1, am: 2, p50: 1, p90: 3, p95: 3, p99: 4 } as Record<string, number>)[s] ?? 2})`,
  dashed: s === "am" || s === "p90",
});
