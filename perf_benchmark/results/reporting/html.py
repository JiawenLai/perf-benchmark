from __future__ import annotations

import html
import json
from datetime import datetime
from pathlib import Path
from string import Template
from typing import Any, Mapping

from perf_benchmark.core.models import MetricName


_TEMPLATE = Template(
    (Path(__file__).with_name("report_template.html")).read_text(encoding="utf-8")
)
_KPI_FIELDS = (
    ("请求总数", ("total",), "requests", 1),
    ("成功请求", ("succeeded",), "requests", 1),
    ("请求吞吐", ("request_throughput",), "req/s", 1),
    ("输出吞吐", ("output_token_throughput",), "tokens/s", 1),
    ("Mean TTFT", ("ttft", "mean"), "ms", 1),
    ("Mean E2EL", ("e2e", "mean"), "ms", 1),
    ("Mean TPOT", ("tpot", "mean"), "ms/token", 1),
    ("Decode 算术平均", (MetricName.DECODE_THROUGHPUT.value, "mean"), "tokens/s", 1),
    ("Decode 调和口径", ("decode_throughput_harmonic_mean",), "tokens/s", 1),
    ("Decode token 加权", ("decode_throughput_token_weighted_mean",), "tokens/s", 1),
    ("Cache token 命中率", ("token_cache_token_hit_rate",), "%", 100),
    ("Prefill 算术平均", (MetricName.PREFILL_THROUGHPUT.value, "mean"), "tokens/s", 1),
    ("Goodput", ("goodput", "percentage"), "%", 1),
    ("会话成功率", ("session_success_rate",), "%", 100),
    ("Mean 会话时长", ("session_duration", "mean"), "ms", 1),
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
_DISTRIBUTION_SUMMARIES = (
    ("TTFT", "ttft", "ms"), ("TPOT", "tpot", "ms/token"),
    ("ITL", "itl", "ms"), ("E2EL", "e2e", "ms"),
    ("Prefill throughput", MetricName.PREFILL_THROUGHPUT.value, "tokens/s"),
    ("Decode throughput", MetricName.DECODE_THROUGHPUT.value, "tokens/s"),
)
_SESSION_KPI_NAMES = {"session_success_rate", "session_duration"}


def render_trial_html(report: Any) -> str:
    config, run_facts, trial_facts = report.effective_config, report.run_facts, report.trial_facts
    target, dataset, runtime = (
        _mapping(config.get("target")), _mapping(config.get("dataset")),
        _mapping(run_facts.get("route")),
    )
    run_status = str(getattr(report, "run_status", "completed"))
    status = (
        f"interrupted (trial: {report.status})"
        if run_status == "interrupted"
        else str(report.status)
    )
    return _TEMPLATE.substitute(
        page_title=_text(f"性能报告 {report.trial_id}"),
        generated_at=_text(datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")),
        model=_text(target.get("model") or "未指定模型"),
        run_id=_text(report.run_id),
        trial_id=_text(report.trial_id),
        status=_text(status),
        status_class=f"status-{run_status if run_status == 'interrupted' else status}"
        if run_status == "interrupted" or status in {"success", "completed", "failed"}
        else "status-other",
        environment_rows=_environment_rows(report, target, dataset, runtime, run_facts, trial_facts),
        metadata_section=_metadata_section(_mapping(config.get("metadata"))),
        summary_cards=_summary_cards(report.summary),
        distribution_summary_rows=_distribution_summary_rows(report.summary),
        decode_method_rows=_decode_method_rows(report.summary),
        distributions=_distributions(report.distributions),
        summary_rows=_rows(report.summary),
        diagnostics_json=_json(report.diagnostics),
        config_json=_json(config),
        run_facts_json=_json(run_facts),
        trial_facts_json=_json(trial_facts),
        scheduling_json=_json({"executions": report.scheduling}),
    )


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _nested(value: Mapping[str, Any], path: tuple[str, ...]) -> Any:
    current: Any = value
    for key in path:
        if not isinstance(current, Mapping):
            return None
        current = current.get(key)
    return current


def _number(value: Any) -> str:
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        return f"{value:,.3f}".rstrip("0").rstrip(".")
    return str(value)


def _value(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, (dict, list)):
        return f"<code>{_text(json.dumps(value, ensure_ascii=False, separators=(',', ':')))}</code>"
    return _text(_number(value))


def _rows(values: Mapping[str, Any]) -> str:
    return "".join(
        f"<tr><td>{_text(key)}</td><td>{_value(value)}</td></tr>" for key, value in values.items()
    )


def _environment_rows(
    report: Any, target: Mapping[str, Any], dataset: Mapping[str, Any], runtime: Mapping[str, Any],
    run_facts: Mapping[str, Any], trial_facts: Mapping[str, Any],
) -> str:
    values = (
        ("模型", target.get("model")),
        ("推理服务地址", target.get("base_url")),
        ("协议 / Endpoint", f"{target.get('protocol', '—')} / {target.get('endpoint', '—')}"),
        ("流式响应", target.get("stream")),
        ("测试负载", report.workload_kind),
        ("负载配置", report.workload_config),
        ("数据集", dataset.get("path")),
        ("数据集 Normalizer", dataset.get("normalizer")),
        ("运行平台", runtime.get("platform")),
        (
            "Python / 工具版本",
            f"{runtime.get('python_version', '—')} / {runtime.get('tool_version', '—')}",
        ),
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
        f'<tr><td>{_text(_METADATA_LABELS.get(key, key))}</td><td><div class="meta-value" title="{_text(_plain(value))}">{_value(value)}</div></td></tr>'
        for key, value in metadata.items()
    )
    return f'<section class="card"><h2>模型服务与环境元信息</h2><table class="meta-table"><thead><tr><th>字段</th><th>值</th></tr></thead><tbody>{rows}</tbody></table></section>'


def _summary_cards(summary: Mapping[str, Any]) -> str:
    cards = []
    for label, path, unit, multiplier in _KPI_FIELDS:
        if path[0] in _SESSION_KPI_NAMES and not summary.get("sessions_started"):
            continue
        value = _nested(summary, path)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            cards.append(
                f'<div class="kpi"><div class="kpi-label">{label}</div><div class="kpi-value">{_number(value * multiplier)}<span class="kpi-unit">{unit}</span></div></div>'
            )
    return "".join(cards) or '<div class="empty">暂无汇总指标</div>'


def _distribution_summary_rows(summary: Mapping[str, Any]) -> str:
    rows = []
    for label, key, unit in _DISTRIBUTION_SUMMARIES:
        values = _mapping(summary.get(key))
        if not values.get("count"):
            continue
        cells = (label, values["count"], values.get("mean"), values.get("trimmed_mean_10pct"), values.get("p50"),
                 values.get("minimum"), values.get("maximum"), values.get("p90"),
                 values.get("p95"), values.get("p99"), unit)
        rows.append("<tr>" + "".join(f"<td>{_value(value)}</td>" for value in cells) + "</tr>")
    return "".join(rows) or '<tr><td colspan="11">暂无分布统计</td></tr>'


def _decode_method_rows(summary: Mapping[str, Any]) -> str:
    values = (
        ("逐请求算术平均", (decode := _mapping(summary.get(MetricName.DECODE_THROUGHPUT.value))).get("mean"), "每个请求 decode tok/s 等权平均"),
        ("1 / Mean TPOT", summary.get("decode_throughput_harmonic_mean"), "先平均 TPOT，再取倒数；等价于逐请求吞吐的调和口径"),
        ("按 decoded token 加权", summary.get("decode_throughput_token_weighted_mean"), "按每个请求首 token 后的输出 token 数加权"),
        ("去最高和最低 10% 后均值", decode.get("trimmed_mean_10pct"), "降低两端离群点的影响"),
        ("P10 / P5 / P1", " / ".join("—" if decode.get(key) is None else _number(decode[key]) for key in ("p10", "p5", "p1")), "吞吐应关注低尾，数值越低代表慢请求越明显"),
    )
    return "".join(
        "<tr>" + "".join(f"<td>{_value(value)}</td>" for value in row) + "</tr>"
        for row in values
    )


def _distributions(items: tuple[Any, ...]) -> str:
    return "".join(_histogram(item) for item in items) or '<div class="empty">暂无分布数据</div>'


def _histogram(item: Any) -> str:
    maximum = max((entry.count for entry in item.bins), default=1)
    bins = "".join(
        f'<div class="histogram-bin"><span class="histogram-range" title="{_range(entry, item.unit)}">{_range(entry, item.unit)}</span><span class="histogram-track"><span class="histogram-fill" style="width:{entry.count / maximum * 100:.2f}%"></span></span><span class="histogram-count">{entry.count}</span></div>'
        for entry in item.bins
    )
    return f'<section class="metric-section" data-metric="{_text(item.metric)}"><div class="metric-heading"><h3>{_text(item.label)}</h3><span class="metric-count">{item.count} samples</span></div>{bins}</section>'


def _range(item: Any, unit: str) -> str:
    return _text(f"{' - '.join(f'{bound:.3g}' for bound in ((item.lower,) if item.lower == item.upper else (item.lower, item.upper)))} {unit}")


def _json(value: Mapping[str, Any]) -> str:
    return _text(json.dumps(value, ensure_ascii=False, indent=2))


def _plain(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)


def _text(value: Any) -> str:
    return html.escape(str(value), quote=True)
