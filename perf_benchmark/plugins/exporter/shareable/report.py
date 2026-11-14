"""Single-run shareable report built only from ResultReader summaries.

A/B comparison layout is deferred. Each Trial repeats this template. No
cross-trial delta is computed. SLO value cells are the constant PENDING.
Measured numbers are never copied into that section.
"""

from __future__ import annotations

import html
import math
from dataclasses import dataclass

from perf_benchmark.app.results.projections import cache_warmup_summary
from perf_benchmark.plugins.exporter.shareable.redact import redact_text

TEMPLATE_ID = "shareable-v1"
DISCLAIMER = (
    "Placeholder disclaimer: this is a shareable results skeleton, not a pass/fail certificate. "
    "SLO thresholds and acceptable accuracy tolerances are PENDING (TBD) and are not filled in "
    "by this template. The external field whitelist is TBD. "
    "Default redaction removes URL userinfo, local filesystem paths, and obvious secrets or keys. "
    "This report does not replace the Observation workbench and does not include internal debug "
    "artifacts. A/B comparison layout is deferred: trials reuse this single-run template and no "
    "cross-trial delta is computed."
)
SLO_NOTE = (
    "SLO thresholds and accuracy tolerances are TBD. Value cells stay PENDING. "
    "Measured results in the core table are not thresholds and are not copied here."
)
_PENDING = "PENDING"
_DISTRIBUTIONS = (("ttft", "TTFT"), ("itl", "ITL"))
_THROUGHPUT = (
    ("workload_rps", "Request throughput"),
    ("workload_completion", "Output throughput"),
)
_GOODPUT = (("goodput_rate", "Goodput"), ("request_goodput", "Request goodput"))
_PERCENTILES = ("p50", "p90", "p95", "p99")
_METRIC_NAMES = (
    "ttft",
    "itl",
    "workload_rps",
    "workload_completion",
    "goodput_rate",
    "request_goodput",
    "succeeded",
    "failed",
)
_PLUGINS = (
    ("loader.plugin", "loader"),
    ("normalization.plugin", "normalization"),
    ("selector.plugin", "selector"),
    ("protocol", "executor"),
    ("scheduler.plugin", "scheduler"),
    ("metrics.plugin", "metrics"),
)
_SLO_ROWS = (
    ("TTFT", "p50"),
    ("TTFT", "p95"),
    ("TTFT", "p99"),
    ("ITL", "p50"),
    ("ITL", "p95"),
    ("ITL", "p99"),
    ("Throughput", "value"),
    ("Goodput", "value"),
)


@dataclass(frozen=True, slots=True)
class Table:
    caption: str
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


@dataclass(frozen=True, slots=True)
class Section:
    title: str
    section_id: str
    paragraphs: tuple[str, ...]
    tables: tuple[Table, ...]


@dataclass(frozen=True, slots=True)
class Report:
    title: str
    disclaimer: str
    sections: tuple[Section, ...]


def build_report(run_id: str, results) -> Report:
    summary = results.summary(run_id)
    if summary.get("status") not in {"succeeded", "failed", "cancelled"}:
        raise ValueError(
            "shareable report requires a terminal Run; retry after execution finishes"
        )
    evidence = _evidence(results, run_id)
    trials = tuple(results.trials(run_id))
    views = tuple(_trial_view(results, run_id, trial, evidence) for trial in trials)
    title = _cell(summary.get("name") or "Shareable results")
    return Report(
        title=title,
        disclaimer=redact_text(DISCLAIMER),
        sections=(
            _summary_section(summary, evidence, views),
            _core_section(views),
            _conditions_section(evidence, views),
            _slo_section(),
        ),
    )


def render_markdown(report: Report) -> str:
    lines = [f"# {report.title}", "", report.disclaimer, ""]
    for section in report.sections:
        lines.append(f"## {section.title}")
        lines.append("")
        for paragraph in section.paragraphs:
            lines.append(paragraph)
            lines.append("")
        for table in section.tables:
            if table.caption:
                lines.append(table.caption)
                lines.append("")
            lines.extend(_markdown_table(table))
            lines.append("")
    return redact_text("\n".join(lines).rstrip() + "\n")


def render_html(report: Report) -> str:
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        f"<title>{_esc(report.title)}</title>",
        "<style>",
        "body{font-family:system-ui,sans-serif;max-width:960px;margin:2rem auto;"
        "padding:0 1rem;color:#1c1c1c;line-height:1.45}",
        "table{border-collapse:collapse;width:100%;margin:0.5rem 0 1.5rem}",
        "th,td{border:1px solid #ccc;padding:0.35rem 0.5rem;text-align:left;vertical-align:top}",
        "th{background:#f4f4f4}",
        ".disclaimer{background:#fff8e8;border:1px solid #e6d7a2;padding:0.75rem 1rem}",
        "</style>",
        "</head>",
        "<body>",
        f"<h1>{_esc(report.title)}</h1>",
        f'<p class="disclaimer">{_esc(report.disclaimer)}</p>',
    ]
    for section in report.sections:
        parts.append(f'<section id="{section.section_id}">')
        parts.append(f"<h2>{_esc(section.title)}</h2>")
        for paragraph in section.paragraphs:
            parts.append(f"<p>{_esc(paragraph)}</p>")
        for table in section.tables:
            parts.append("<table>")
            if table.caption:
                parts.append(f"<caption>{_esc(table.caption)}</caption>")
            parts.append("<thead><tr>")
            parts.extend(f"<th>{_esc(header)}</th>" for header in table.headers)
            parts.append("</tr></thead><tbody>")
            for row in table.rows:
                parts.append("<tr>")
                parts.extend(f"<td>{_esc(cell)}</td>" for cell in row)
                parts.append("</tr>")
            parts.append("</tbody></table>")
        parts.append("</section>")
    parts.append("</body></html>")
    return redact_text("\n".join(parts) + "\n")


def _summary_section(summary, evidence, views) -> Section:
    counts = _totals(views)
    rows = (
        ("Template", TEMPLATE_ID),
        ("Run", _cell(summary.get("run_id"))),
        ("Status", _cell(summary.get("status"))),
        ("Model", _condition(evidence, "model")[1]),
        ("Endpoint kind", _endpoint_kind(evidence)),
        ("Load shape", _cover_load(views)),
        ("Window", _cover_window(views)),
        ("Conclusion", _conclusion(summary, counts, len(views))),
    )
    return Section(
        "Summary",
        "summary",
        (),
        (Table("", ("Field", "Value"), tuple(tuple(redact_text(cell) for cell in row) for row in rows)),),
    )


def _core_section(views) -> Section:
    tables = []
    if not views:
        return Section("Core metrics", "core-metrics", ("No trials were recorded.",), ())
    for view in views:
        tables.append(Table(
            f"Trial {view['name']} ({view['trial_id']}), window {view['window']}",
            ("Outcome", "Count", "Availability"),
            (
                ("succeeded", view["succeeded"], view["succeeded_availability"]),
                ("failed", view["failed"], view["failed_availability"]),
            ),
        ))
        tables.append(Table(
            "",
            ("Metric", "Unit", "Availability", "p50", "p90", "p95", "p99", "Value"),
            view["metrics"],
        ))
    return Section("Core metrics", "core-metrics", (), tuple(tables))


def _conditions_section(evidence, views) -> Section:
    recipe_status, recipe_value = _recipe(evidence, views)
    rows = [
        ("Tool git SHA", *_git_sha(evidence)),
        ("Tokenizer fingerprint", *_condition(evidence, "tokenizer_fingerprint")),
        ("Recipe / plugin id", recipe_status, recipe_value),
    ]
    for view in views:
        prefix = "" if len(views) == 1 else f"{view['name']} "
        rows.append((f"{prefix}Concurrency", view["concurrency_status"], view["concurrency"]))
        rows.append((f"{prefix}Duration", view["duration_status"], view["duration"]))
        rows.append((f"{prefix}Warmup", view["warmup_status"], view["warmup"]))
        if view["cache_warmup"]:
            rows.append((f"{prefix}Cache warmup", "observed", view["cache_warmup"]))
    redacted = tuple(tuple(redact_text(cell) for cell in row) for row in rows)
    return Section(
        "Experiment conditions",
        "experiment-conditions",
        (),
        (Table("", ("Condition", "Status", "Value"), redacted),),
    )


def _slo_section() -> Section:
    rows = tuple((metric, statistic, _PENDING, _PENDING) for metric, statistic in _SLO_ROWS)
    return Section(
        "SLO",
        "slo",
        (SLO_NOTE,),
        (Table("", ("Metric", "Statistic", "Threshold", "Status"), rows),),
    )


def _trial_view(results, run_id, trial, evidence) -> dict:
    trial_id = _cell(trial.get("trial_id"))
    window = _primary_window(results.metric_windows(run_id, scope="trial", scope_id=trial.get("trial_id")))
    points = {}
    window_name = "unknown"
    if window is not None:
        window_name = _cell(window.get("window"))
        points = results.metric_points(
            run_id,
            scope="trial",
            scope_id=trial.get("trial_id"),
            window=window.get("window"),
            names=_METRIC_NAMES,
        )
    succeeded, succeeded_availability = _count(points, "succeeded")
    failed, failed_availability = _count(points, "failed")
    duration, duration_status = _duration(window)
    warmup, warmup_status = _warmup(trial, evidence)
    concurrency, concurrency_status = _concurrency(trial)
    return {
        "trial_id": trial_id,
        "name": _cell(trial.get("name") or trial_id),
        "window": window_name,
        "load_shape": _load_shape(trial.get("load_profile")),
        "succeeded": succeeded,
        "succeeded_availability": succeeded_availability,
        "failed": failed,
        "failed_availability": failed_availability,
        "succeeded_number": _numeric_count(points, "succeeded"),
        "failed_number": _numeric_count(points, "failed"),
        "metrics": _metric_rows(points),
        "concurrency": concurrency,
        "concurrency_status": concurrency_status,
        "duration": duration,
        "duration_status": duration_status,
        "warmup": warmup,
        "warmup_status": warmup_status,
        "cache_warmup": cache_warmup_summary(trial.get("metadata") or {}),
        "metadata_recipe": _metadata_recipe(trial),
    }


def _metric_rows(points) -> tuple[tuple[str, ...], ...]:
    rows = [_distribution_row(points, key, label) for key, label in _DISTRIBUTIONS]
    rows.extend(_scalar_row(points, key, label) for key, label in _THROUGHPUT)
    rows.extend(_scalar_row(points, key, label) for key, label in _GOODPUT if key in points)
    return tuple(rows)


def _distribution_row(points, key, label) -> tuple[str, ...]:
    point = points.get(key)
    if point is None:
        return (label, "unknown", "not_recorded", *(("unavailable",) * 4), "n/a")
    return (
        label,
        _cell(point.get("unit")),
        _availability(point),
        *(_statistic(point, name) for name in _PERCENTILES),
        "n/a",
    )


def _scalar_row(points, key, label) -> tuple[str, ...]:
    point = points.get(key)
    if point is None:
        return (label, "unknown", "not_recorded", "n/a", "n/a", "n/a", "n/a", "unavailable")
    return (
        label,
        _cell(point.get("unit")),
        _availability(point),
        "n/a",
        "n/a",
        "n/a",
        "n/a",
        _statistic(point, "value"),
    )


def _statistic(point, name) -> str:
    if point.get("availability") != "available":
        return "unavailable"
    statistics = point.get("statistics") or {}
    if name not in statistics or statistics[name] is None:
        return "unavailable"
    return _format_number(statistics[name])


def _availability(point) -> str:
    availability = point.get("availability")
    if availability == "available":
        return "available"
    reason = point.get("unavailable_reason")
    if reason:
        return f"unavailable ({_cell(reason)})"
    return "unavailable"


def _count(points, name) -> tuple[str, str]:
    point = points.get(name)
    if point is None:
        return "unavailable", "not_recorded"
    return _statistic(point, "value"), _availability(point)


def _numeric_count(points, name):
    point = points.get(name)
    if not isinstance(point, dict) or point.get("availability") != "available":
        return None
    value = (point.get("statistics") or {}).get("value")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _totals(views):
    if not views:
        return None
    succeeded = [view["succeeded_number"] for view in views]
    failed = [view["failed_number"] for view in views]
    if any(value is None for value in (*succeeded, *failed)):
        return None
    return sum(succeeded), sum(failed)


def _conclusion(summary, counts, trial_count) -> str:
    status = _cell(summary.get("status"))
    deferred = " A/B comparison layout is deferred." if trial_count > 1 else ""
    if counts is None:
        return (
            f"Run {status}. Success and failure counts were not fully observed."
            f"{deferred} SLO thresholds are PENDING."
        )
    succeeded, failed = (_format_number(value) for value in counts)
    across = f" across {trial_count} trials" if trial_count > 1 else ""
    return (
        f"Run {status}: {succeeded} succeeded, {failed} failed{across}."
        f"{deferred} SLO thresholds are PENDING."
    )


def _evidence(results, run_id) -> dict:
    measured = results.measurements(run_id, scope="run", scope_id=run_id)
    if not isinstance(measured, dict):
        return {}
    evidence = measured.get("evidence")
    return evidence if isinstance(evidence, dict) else {}


def _primary_window(windows):
    recorded = tuple(windows or ())
    for window in recorded:
        if isinstance(window, dict) and window.get("window") == "overall":
            return window
    for window in recorded:
        if isinstance(window, dict):
            return window
    return None


def _condition(evidence, key) -> tuple[str, str]:
    conditions = evidence.get("conditions") if isinstance(evidence, dict) else None
    row = conditions.get(key) if isinstance(conditions, dict) else None
    if not isinstance(row, dict):
        return "unknown", "unknown"
    status = row.get("status")
    if status not in {"observed", "declared", "unknown"}:
        status = "unknown"
    return status, _cell(row.get("value"))


def _git_sha(evidence) -> tuple[str, str]:
    status, _value = _condition(evidence, "tool_git_sha")
    conditions = evidence.get("conditions") if isinstance(evidence, dict) else None
    row = conditions.get("tool_git_sha") if isinstance(conditions, dict) else None
    value = row.get("value") if isinstance(row, dict) else None
    if isinstance(value, dict):
        long = value.get("long")
        short = value.get("short")
        shown = long if isinstance(long, str) and long else short
        return status, _cell(shown)
    return status, _cell(value)


def _endpoint_kind(evidence) -> str:
    _status, protocol = _condition(evidence, "protocol")
    _stream_status, stream = _condition(evidence, "stream")
    if stream == "true":
        mode = "streaming"
    elif stream == "false":
        mode = "non-streaming"
    else:
        mode = ""
    if protocol == "unknown" and not mode:
        return "unknown"
    if protocol == "unknown":
        return mode
    if not mode:
        return protocol
    return f"{protocol}, {mode}"


def _recipe(evidence, views) -> tuple[str, str]:
    parts = []
    known = False
    status, value = _condition(evidence, "recipe")
    parts.append(f"recipe={value}")
    if status in {"observed", "declared"} and value != "unknown":
        known = True
    for key, label in _PLUGINS:
        status, value = _condition(evidence, key)
        parts.append(f"{label}={value}")
        if status in {"observed", "declared"} and value != "unknown":
            known = True
    seen = []
    for view in views:
        for label, item in view.get("metadata_recipe") or ():
            piece = f"{label}={item}"
            if piece not in seen:
                seen.append(piece)
                known = True
    parts.extend(seen)
    return ("observed" if known else "unknown"), "; ".join(parts)


def _metadata_recipe(trial) -> tuple[tuple[str, str], ...]:
    metadata = trial.get("metadata") if isinstance(trial.get("metadata"), dict) else {}
    found = []
    for key in ("recipe_id", "recipe_fingerprint"):
        value = metadata.get(key)
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            continue
        found.append((key, _cell(value)))
    return tuple(found)


def _cover_load(views) -> str:
    shapes = {view["load_shape"] for view in views}
    if len(shapes) == 1:
        return next(iter(shapes))
    if not shapes:
        return "unknown"
    return "varies by trial"


def _cover_window(views) -> str:
    names = {view["window"] for view in views}
    if len(names) == 1:
        return next(iter(names))
    if not names:
        return "unknown"
    return "per trial (overall when that window was recorded)"


def _load_shape(profile) -> str:
    if not isinstance(profile, dict) or not profile.get("mode"):
        return "unknown"
    parts = [_cell(profile.get("mode"))]
    arrival = profile.get("arrival_distribution")
    if isinstance(arrival, str) and arrival:
        parts.append(_cell(arrival))
    load = profile.get("load")
    if isinstance(load, dict) and (load.get("ramp_up_s") is not None or load.get("hold_s") is not None):
        ramp = _cell(load.get("ramp_up_s"))
        hold = _cell(load.get("hold_s"))
        parts.append(f"ramp {ramp}s / hold {hold}s")
    return " ".join(parts)


def _concurrency(trial) -> tuple[str, str]:
    profile = trial.get("load_profile") if isinstance(trial.get("load_profile"), dict) else {}
    limits = trial.get("resource_limits") if isinstance(trial.get("resource_limits"), dict) else {}
    for source, key in (
        (profile, "target_concurrency"),
        (profile, "max_concurrency"),
        (profile, "max_active_sessions"),
        (limits, "max_concurrency"),
    ):
        value = source.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            continue
        if value == "":
            continue
        return "observed", f"{key}={_cell(value)}"
    return "unknown", "unknown"


def _duration(window) -> tuple[str, str]:
    if not isinstance(window, dict) or window.get("duration_s") is None:
        return "unknown", "unknown"
    return f"{_format_number(window.get('duration_s'))} s", "observed"


def _warmup(trial, evidence) -> tuple[str, str]:
    parts = []
    statuses = []
    conditions = evidence.get("conditions") if isinstance(evidence, dict) else {}
    if isinstance(conditions, dict):
        for key in sorted(conditions):
            if key == "cache_warmup_policy" or "warmup" not in key or not isinstance(conditions[key], dict):
                continue
            value = conditions[key].get("value")
            if value is None:
                continue
            status = conditions[key].get("status")
            if status not in {"observed", "declared"}:
                status = "observed"
            statuses.append(status)
            parts.append(f"{key}={_cell(value)}")
    scheduling = trial.get("scheduling") if isinstance(trial.get("scheduling"), dict) else {}
    if isinstance(scheduling.get("warmup_completed"), bool):
        statuses.append("observed")
        parts.append(f"warmup_completed={_cell(scheduling['warmup_completed'])}")
    metadata = trial.get("metadata") if isinstance(trial.get("metadata"), dict) else {}
    preparation = metadata.get("preparation") if isinstance(metadata.get("preparation"), dict) else {}
    for key in sorted(preparation):
        if "warmup" not in key:
            continue
        value = preparation[key]
        if isinstance(value, (dict, list)) or value is None:
            continue
        statuses.append("observed")
        parts.append(f"{key}={_cell(value)}")
    if not parts:
        return "unknown", "unknown"
    status = "observed" if "observed" in statuses else "declared"
    return "; ".join(parts), status


def _cell(value) -> str:
    if value is None:
        return "unknown"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return _format_number(value)
    if isinstance(value, dict):
        return "unknown"
    text = " ".join(str(value).split()).replace("|", "/")
    return redact_text(text)


def _format_number(value) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "unavailable"
    if isinstance(value, float) and not math.isfinite(value):
        return "unavailable"
    if isinstance(value, float) and value.is_integer() and abs(value) < 10**15:
        return str(int(value))
    if isinstance(value, float):
        return format(value, ".6g")
    return str(value)


def _markdown_table(table: Table) -> list[str]:
    header = "| " + " | ".join(table.headers) + " |"
    rule = "| " + " | ".join("---" for _ in table.headers) + " |"
    body = ["| " + " | ".join(row) + " |" for row in table.rows]
    return [header, rule, *body]


def _esc(value: str) -> str:
    return html.escape(value, quote=True)
