"""Read-only Pareto for one completed sweep.values Run.

X is the persisted per-request ``decode_throughput`` arithmetic mean (tok/s).
Y is the persisted ``workload_completion`` value (tok/s): completion tokens
divided by the sweep measurement window. ``effective_decode_throughput`` is
not the vertical axis. Acceptance rate and nextn are labels only; they do
not scale either coordinate, and TTFT, ITL, and TPOT are not recomputed.
"""

from __future__ import annotations

import html
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from perf_benchmark.pipeline.contracts.results import ResultReader

X_METRIC = "decode_throughput"
X_STATISTIC = "am"
Y_METRIC = "workload_completion"
Y_STATISTIC = "value"
PER_GPU_METRIC = "workload_completion_per_gpu"
_DIMENSIONS = ("nextn", "acceptance_rate", "speculative_acceptance_proxy")

NOTE = (
    "横轴是 decode_throughput 的算术均值 am，单位 tok/s，表示逐请求 decode 速率，即每用户 tok/s。"
    "纵轴是 workload_completion 的 value，单位 tok/s，表示窗口内完成 token 数除以测量窗口时长；"
    "不使用 effective_decode_throughput。"
    "实线只连接负载有效且 SLO 通过、并且两项指标都可用的点。"
    "失败或 indeterminate 若仍有这两项指标则画成虚点，否则省略。一点失败不取消整张图。"
    "nextn 与声明的接受率只作为扫描维度，不按 τ 缩放吞吐，也不改 TTFT、ITL、TPOT。"
    "workload_completion_per_gpu 使用配置的 gpu_count 做分母；未配置则该列为空。"
    "跨 Run 合并 Pareto 不在本图实现。"
)


@dataclass(frozen=True, slots=True)
class ParetoPoint:
    axis_value: int | float
    status: str
    included: bool
    per_user_tok_s: float | None
    total_tok_s: float | None
    per_gpu_tok_s: float | None
    trial_id: str | None


@dataclass(frozen=True, slots=True)
class ParetoChart:
    axis: str
    window: str
    points: tuple[ParetoPoint, ...]
    dimensions: tuple[tuple[str, int | float], ...]
    svg: str
    plotted: bool
    show_per_gpu: bool
    x_metric: str = X_METRIC
    x_statistic: str = X_STATISTIC
    y_metric: str = Y_METRIC
    y_statistic: str = Y_STATISTIC
    per_gpu_metric: str = PER_GPU_METRIC
    unit: str = "tok/s"
    note: str = NOTE


def pareto_chart(results: ResultReader, run_id: str) -> ParetoChart | None:
    records = results.sweep_records(run_id)
    if not records:
        return None
    definition = next(
        (record.definition for record in records if record.phase == "definition" and isinstance(record.definition, Mapping)),
        None,
    )
    final = records[-1]
    values = None if definition is None else definition.get("values")
    if (
        definition is None
        or not isinstance(values, Sequence)
        or isinstance(values, (str, bytes))
        or not values
        or final.phase != "finished"
        or final.status != "completed"
    ):
        return None
    window = _window(definition)
    grouped: dict[int | float, list] = {}
    for record in records:
        if record.phase != "probe" or record.value is None:
            continue
        grouped.setdefault(_bucket(grouped, record.value), []).append(record)
    points = tuple(
        _point(results, run_id, window, value, grouped.get(_bucket(grouped, value), []))
        for value in values
    )
    solid = [point for point in points if point.included and _ready(point)]
    return ParetoChart(
        final.axis,
        window,
        points,
        _dimensions(definition),
        _svg(points) if solid else "",
        bool(solid),
        any(point.per_gpu_tok_s is not None for point in points),
    )


def _window(definition: Mapping) -> str:
    slo = definition.get("slo")
    if isinstance(slo, Mapping) and isinstance(slo.get("window"), str) and slo["window"]:
        return slo["window"]
    return "overall"


def _dimensions(definition: Mapping) -> tuple[tuple[str, int | float], ...]:
    axis = definition.get("axis")
    return tuple(
        (key, definition[key])
        for key in _DIMENSIONS
        if key in definition and key != axis and isinstance(definition[key], (int, float)) and not isinstance(definition[key], bool)
    )


def _bucket(grouped: dict[int | float, list], value: int | float) -> int | float:
    for key in grouped:
        if _same(key, value):
            return key
    return value


def _same(left: object, right: object) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return False
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return math.isclose(float(left), float(right), rel_tol=0, abs_tol=1e-9)
    return left == right


def _point(results, run_id, window, value, rows) -> ParetoPoint:
    statuses = {row.status for row in rows}
    validity = [item for row in rows for item in row.validity]
    included = statuses == {"pass"} and bool(validity) and all(item.status == "pass" for item in validity)
    status = next(iter(statuses)) if len(statuses) == 1 else "mixed" if statuses else "missing"
    chosen = _coordinates(results, run_id, window, [trial_id for row in rows for trial_id in row.trial_ids])
    if chosen is None:
        return ParetoPoint(value, status, included, None, None, None, None)
    per_user, total, per_gpu, trial_id = chosen
    return ParetoPoint(value, status, included, per_user, total, per_gpu, trial_id)


def _coordinates(results, run_id, window, trial_ids):
    chosen = None
    for trial_id in dict.fromkeys(trial_ids):
        metrics = results.metric_points(
            run_id, scope="trial", scope_id=trial_id, window=window,
            names=(X_METRIC, Y_METRIC, PER_GPU_METRIC),
        )
        per_user = _statistic(metrics, X_METRIC, X_STATISTIC)
        total = _statistic(metrics, Y_METRIC, Y_STATISTIC)
        if per_user is None or total is None:
            continue
        per_gpu = _statistic(metrics, PER_GPU_METRIC, "value")
        if chosen is None or total < chosen[1]:
            chosen = (per_user, total, per_gpu, trial_id)
    return chosen


def _statistic(metrics: Mapping, name: str, statistic: str) -> float | None:
    point = metrics.get(name)
    if not isinstance(point, Mapping):
        return None
    meta = point.get("statistic_metadata", {}).get(statistic, {})
    if isinstance(meta, Mapping) and meta.get("availability") not in {None, "available"}:
        return None
    if not meta and point.get("availability") != "available":
        return None
    value = point.get("statistics", {}).get(statistic)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        return None
    return float(value)


def _ready(point: ParetoPoint) -> bool:
    return point.per_user_tok_s is not None and point.total_tok_s is not None


def _svg(points: Sequence[ParetoPoint]) -> str:
    solid = [point for point in points if point.included and _ready(point)]
    dashed = [point for point in points if not point.included and _ready(point)]
    width, height, left, right, top, bottom = 680, 380, 72, 28, 28, 52
    xs = [point.per_user_tok_s for point in solid + dashed if point.per_user_tok_s is not None]
    ys = [point.total_tok_s for point in solid + dashed if point.total_tok_s is not None]
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    if xmin == xmax:
        xmin, xmax = xmin - 1.0, xmax + 1.0
    if ymin == ymax:
        ymin, ymax = ymin - 1.0, ymax + 1.0

    def xpos(value: float) -> float:
        return left + (value - xmin) / (xmax - xmin) * (width - left - right)

    def ypos(value: float) -> float:
        return top + (ymax - value) / (ymax - ymin) * (height - top - bottom)

    ordered = sorted(solid, key=lambda point: (point.per_user_tok_s or 0, point.total_tok_s or 0))
    label_y = (top + height - bottom) / 2
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" width="100%" '
        'aria-label="Pareto decode_throughput.am versus workload_completion">',
        "<title>Pareto: decode_throughput.am (tok/s per user) vs workload_completion (tok/s)</title>",
        f'<line x1="{left}" y1="{top}" x2="{left}" y2="{height - bottom}" stroke="#597079"/>',
        f'<line x1="{left}" y1="{height - bottom}" x2="{width - right}" y2="{height - bottom}" stroke="#597079"/>',
        f'<text x="{(left + width - right) / 2:.1f}" y="{height - 10}" text-anchor="middle" font-size="12" fill="#172d36">'
        "decode_throughput.am (tok/s per user)</text>",
        f'<text x="16" y="{label_y:.1f}" font-size="12" fill="#172d36" '
        f'transform="rotate(-90 16 {label_y:.1f})">workload_completion (tok/s)</text>',
    ]
    if len(ordered) >= 2:
        poly = " ".join(f"{xpos(point.per_user_tok_s or 0):.2f},{ypos(point.total_tok_s or 0):.2f}" for point in ordered)
        parts.append(f'<polyline fill="none" stroke="#146c64" stroke-width="2" points="{poly}"/>')
    for point in ordered:
        parts.append(
            f'<circle cx="{xpos(point.per_user_tok_s or 0):.2f}" cy="{ypos(point.total_tok_s or 0):.2f}" r="4.5" fill="#146c64">'
            f"<title>{_marker(point)} pass</title></circle>"
        )
    for point in dashed:
        parts.append(
            f'<circle cx="{xpos(point.per_user_tok_s or 0):.2f}" cy="{ypos(point.total_tok_s or 0):.2f}" r="4.5" '
            f'fill="none" stroke="#597079" stroke-dasharray="3 2"><title>{_marker(point)} {html.escape(point.status)}</title></circle>'
        )
    parts.append("</svg>")
    return "".join(parts)


def _marker(point: ParetoPoint) -> str:
    per_user = 0 if point.per_user_tok_s is None else point.per_user_tok_s
    total = 0 if point.total_tok_s is None else point.total_tok_s
    return html.escape(f"{point.axis_value:g} {per_user:.6g} {total:.6g}")
