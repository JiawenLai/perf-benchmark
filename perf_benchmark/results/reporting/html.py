from __future__ import annotations

import html
import json
from datetime import datetime
from pathlib import Path
from string import Template
from typing import Any, Mapping

from perf_benchmark.results.formulas import WINDOW_ORDER
from perf_benchmark.results.metric_catalog import (
    REPORT_STATISTIC_ORDER,
    STATISTIC_LABELS,
    MetricGroup,
)
from perf_benchmark.results.reporting.matrix import (
    visible_metric_definitions,
)


_TEMPLATE = Template(
    (Path(__file__).with_name("report_template.html")).read_text(encoding="utf-8")
)
_METADATA_LABELS = {
    "cpu": "CPU 型号",
    "gpu": "GPU 型号",
    "gpu_count": "GPU 数量",
    "replica_count": "副本数",
    "model": "模型",
    "engine": "推理引擎",
    "mode": "测试模式",
    "dataset_type": "数据集类型",
    "base_url": "推理服务地址",
    "engine_params": "推理引擎参数",
    "software_info": "软件信息",
    "hardware_info": "硬件信息",
}
_WINDOW_LABELS = {
    "overall": "Overall",
    "last30s": "Last 30s",
    "drop_first_20pct": "Drop first 20%",
    "steady": "Steady",
    "steady_core": "Steady core (-10%/-10%)",
}


def render_trial_html(report: Any) -> str:
    config, run_facts, trial_facts = report.effective_config, report.run_facts, report.trial_facts
    target, dataset, runtime = (
        _mapping(config.get("target")),
        _mapping(config.get("dataset")),
        _mapping(run_facts.get("route")),
    )
    run_status = str(getattr(report, "run_status", "completed"))
    status = f"interrupted (trial: {report.status})" if run_status == "interrupted" else str(report.status)
    return _TEMPLATE.substitute(
        page_title=_text(f"性能报告 {report.trial_id}"),
        generated_at=_text(datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")),
        model=_text(target.get("model") or "未指定模型"),
        run_id=_text(report.run_id),
        trial_id=_text(report.trial_id),
        status=_text(status),
        status_class=(
            f"status-{run_status if run_status == 'interrupted' else status}"
            if run_status == "interrupted" or status in {"success", "completed", "failed"}
            else "status-other"
        ),
        environment_rows=_environment_rows(report, target, dataset, runtime, run_facts, trial_facts),
        metadata_section=_metadata_section(_mapping(config.get("metadata"))),
        window_headers="".join(
            f"<th>{_text(_WINDOW_LABELS[item])}</th>" for item in WINDOW_ORDER
        ),
        load_overview_rows=_scalar_matrix_rows(report.summary, "load"),
        metric_statistics_rows=_distribution_matrix_rows(report.summary),
        operational_rows=_scalar_matrix_rows(report.summary, "operational"),
        window_notes=_window_notes(report.summary),
        diagnostics_json=_json(report.diagnostics),
        config_json=_json(config),
        run_facts_json=_json(run_facts),
        trial_facts_json=_json(trial_facts),
        scheduling_json=_json({"executions": report.scheduling}),
    )


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _window_matrix(summary: Mapping[str, Any]) -> Mapping[str, Any]:
    return _mapping(summary.get("window_metrics"))


def _metric_point_metadata(summary: Mapping[str, Any]) -> Mapping[str, Any]:
    return _mapping(summary.get("metric_point_metadata"))


def _point_metadata(
    metadata: Mapping[str, Any], window: str, metric: str, statistic: str
) -> Mapping[str, Any]:
    return _mapping(
        _mapping(_mapping(metadata.get(window)).get(metric)).get(statistic)
    )


def _matrix_value(value: Any, unit: str) -> str:
    if value is None:
        return "—"
    if unit in {"requests", "attempts", "sessions", "samples", "tokens", "turns"}:
        return f"{int(value):,}"
    if unit == "ratio":
        return f"{float(value) * 100:.2f}%"
    numeric = float(value)
    if numeric and (abs(numeric) >= 1e9 or abs(numeric) < 1e-3):
        return f"{numeric:.3e}"
    return f"{numeric:.3f}"


def _scalar_matrix_rows(
    summary: Mapping[str, Any],
    group: MetricGroup,
) -> str:
    matrix = _window_matrix(summary)
    metadata = _metric_point_metadata(summary)
    rows = []
    for definition in visible_metric_definitions(group, matrix):
        cells = [definition.label, STATISTIC_LABELS["value"], definition.unit]
        cells.extend(
            _scalar_cell(
                _mapping(_mapping(matrix.get(window)).get(definition.name)),
                definition.unit,
                _point_metadata(metadata, window, definition.name, "value"),
            )
            for window in WINDOW_ORDER
        )
        search = _text(
            f"{definition.label} value {' '.join(_WINDOW_LABELS.values())}".casefold()
        )
        rows.append(
            f'<tr data-search="{search}">'
            + "".join(f"<td>{_text(value)}</td>" for value in cells)
            + "</tr>"
        )
    return "".join(rows)


def _distribution_matrix_rows(summary: Mapping[str, Any]) -> str:
    matrix = _window_matrix(summary)
    metadata = _metric_point_metadata(summary)
    rows = []
    for definition in visible_metric_definitions("distribution", matrix):
        for statistic in REPORT_STATISTIC_ORDER:
            if statistic not in definition.statistics:
                continue
            statistic_label = STATISTIC_LABELS[statistic]
            statistic_unit = "samples" if statistic == "n" else definition.unit
            cells = [definition.label, statistic_label, statistic_unit]
            cells.extend(
                _distribution_cell(
                    _mapping(_mapping(matrix.get(window)).get(definition.name)),
                    statistic,
                    statistic_unit,
                    _point_metadata(metadata, window, definition.name, statistic),
                )
                for window in WINDOW_ORDER
            )
            search_text = (
                f"{definition.label} {statistic_label} "
                f"{' '.join(_WINDOW_LABELS.values())}"
            )
            search = _text(search_text.casefold())
            rows.append(
                f'<tr data-search="{search}">'
                + "".join(f"<td>{_text(value)}</td>" for value in cells)
                + "</tr>"
            )
    return "".join(rows)


def _distribution_cell(
    values: Mapping[str, Any],
    statistic: str,
    unit: str,
    metadata: Mapping[str, Any] | None = None,
) -> str:
    if statistic != "n":
        if statistic in values and values.get(statistic) is None:
            reason = _mapping(metadata).get("unavailable_reason")
            return f"Unavailable ({reason})" if reason else "Unavailable"
        return _matrix_value(values.get(statistic), unit)
    valid, eligible = values.get("n"), values.get("eligible_n")
    if valid is None:
        return "—"
    return f"{int(valid):,}" if eligible is None else f"{int(valid):,}/{int(eligible):,}"


def _scalar_cell(
    values: Mapping[str, Any],
    unit: str,
    metadata: Mapping[str, Any] | None = None,
) -> str:
    if "value" in values and values.get("value") is None:
        reason = _mapping(metadata).get("unavailable_reason")
        return f"Unavailable ({reason})" if reason else "Unavailable"
    return _matrix_value(values.get("value"), unit)


def _window_notes(summary: Mapping[str, Any]) -> str:
    metadata = _mapping(summary.get("window_metadata"))
    items = []
    for window in WINDOW_ORDER:
        values = _mapping(metadata.get(window))
        if not values:
            continue
        duration_ns = values.get("duration_ns")
        duration = f"{float(duration_ns) / 1e9:.3f}s" if duration_ns is not None else "—"
        status = (
            "available"
            if values.get("available")
            else values.get("unavailable_reason") or "unavailable"
        )
        items.append(f"{_WINDOW_LABELS[window]}: {duration}, {status}")
    return " · ".join(_text(item) for item in items)


def _environment_rows(
    report: Any,
    target: Mapping[str, Any],
    dataset: Mapping[str, Any],
    runtime: Mapping[str, Any],
    run_facts: Mapping[str, Any],
    trial_facts: Mapping[str, Any],
) -> str:
    values = (
        ("模型", target.get("model")),
        ("推理服务地址", target.get("base_url")),
        ("协议 / Endpoint", f"{target.get('protocol', '—')} / {target.get('endpoint', '—')}"),
        ("流式响应", target.get("stream")),
        ("测试负载", report.workload_kind),
        ("负载配置", report.workload_config),
        ("数据集", dataset.get("path")),
        ("运行平台", runtime.get("platform")),
        ("Python / 工具版本", f"{runtime.get('python_version', '—')} / {runtime.get('tool_version', '—')}"),
        ("Prepared Dataset", run_facts.get("prepared_dataset_identity")),
        ("Selection", trial_facts.get("selection_artifact_identity")),
        ("Prepared Workload", trial_facts.get("prepared_workload_identity")),
        ("Allocation", _mapping(trial_facts.get("allocation")).get("allocation_hash")),
    )
    return "".join(
        f"<tr><td>{_text(label)}</td><td>{_value(value)}</td></tr>" for label, value in values
    )


def _metadata_section(metadata: Mapping[str, Any]) -> str:
    if not metadata:
        return ""
    rows = "".join(
        f'<tr><td>{_text(_METADATA_LABELS.get(key, key))}</td>'
        f'<td><div class="meta-value" title="{_text(_plain(value))}">{_value(value)}</div></td></tr>'
        for key, value in metadata.items()
    )
    return (
        '<section class="card"><h2>模型服务与环境元信息</h2><table class="meta-table">'
        f'<thead><tr><th>字段</th><th>值</th></tr></thead><tbody>{rows}</tbody></table></section>'
    )


def _value(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, (dict, list)):
        return f"<code>{_text(json.dumps(value, ensure_ascii=False, separators=(',', ':')))}</code>"
    return _text(value)


def _json(value: Mapping[str, Any]) -> str:
    return _text(json.dumps(value, ensure_ascii=False, indent=2))


def _plain(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)


def _text(value: Any) -> str:
    return html.escape(str(value), quote=True)
