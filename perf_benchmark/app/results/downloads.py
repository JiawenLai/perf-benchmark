"""Stream persisted Trial statistics from SQLite or its permanent summary."""

from contextlib import closing
import csv
from importlib.resources import files
from pathlib import Path
import json

from aiohttp import web

from perf_benchmark.pipeline.contracts.results import MetricPoint
from perf_benchmark.plugins.exporter.html.render import render_report
from perf_benchmark.plugins.saver.sqlite.archive import reader_lease
from .projections import TERMINAL


_LABELS = json.loads(files("perf_benchmark.app").joinpath("result_labels.json").read_text("utf-8"))
_UNITS = {
    "ms": "毫秒（ms）",
    "s": "秒（s）",
    "ratio": "比例（ratio，0–1）",
    "boolean": "布尔值（boolean，0/1）",
    "samples": "样本（samples）",
    "requests": "请求（requests）",
    "sessions": "会话（sessions）",
    "turns": "请求轮数（turns）",
    "attempts": "执行次数（attempts）",
    "tokens": "Token（tokens）",
    "req/s": "请求/秒（req/s）",
    "sessions/s": "会话/秒（sessions/s）",
    "tok/s": "Token/秒（tok/s）",
    "tok/event": "Token/输出事件（tok/event）",
    "tokens/request": "Token/请求（tokens/request）",
}
_COLUMNS = (
    "轮次", "轮次名称", "统计时段", "指标", "统计项", "数值", "单位", "数据状态", "不可用原因",
    "有效样本数", "预期样本数", "缺失样本数", "轮次状态", "数据来源", "公式版本",
    "测试任务 ID", "轮次 ID", "时段代码", "指标代码", "统计项代码",
)


def _label(group, code):
    return _LABELS[group].get(code, code)


def _row(run_id, trial, point):
    reason = point.unavailable_reason
    description = _label("reasons", reason)
    return (
        trial["ordinal"] + 1 if trial else None,
        trial["name"] if trial else None,
        _label("windows", point.window),
        _label("metrics", point.metric),
        _label("statistics", point.statistic),
        point.value,
        _UNITS.get(point.unit, point.unit),
        _label("states", point.availability),
        f"{description}（{reason}）" if description != reason else reason,
        point.valid_sample_count,
        point.expected_sample_count,
        point.missing_sample_count,
        _label("states", trial["status"]) if trial else None,
        point.source,
        point.formula_version,
        run_id,
        point.scope_id,
        point.window,
        point.metric,
        point.statistic,
    )


def _cell(value):
    # Spreadsheet formula prefixes are meaningful in user-defined identifiers.
    if isinstance(value, str) and (
        value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n"))
    ):
        return "'" + value
    return value


def write_download(catalog, run_id, path, task_directory):
    reader = catalog.reader(run_id)
    if task_directory is not None and Path(reader.location) not in (
        task_directory / "results.sqlite", task_directory / "results.sqlite.archive",
    ):
        raise web.HTTPConflict(text="此任务尚无自己的正式结果。")
    with reader_lease(reader.location):
        if reader.run_record(run_id).status not in TERMINAL:
            raise web.HTTPConflict(text="测试结束后可导出结果。")
        if path.name == "report.html":
            render_report(run_id, reader, path)
            return
        trials = {trial["trial_id"]: trial for trial in reader.trials(run_id)}
        with path.open("w", encoding="utf-8-sig", newline="") as stream, closing(reader.iter_summary_records(run_id)) as records:
            writer = csv.writer(stream)
            writer.writerow(_COLUMNS)
            for point in records:
                if isinstance(point, MetricPoint) and point.scope == "trial" and not point.window.startswith("timeline:"):
                    writer.writerow(map(_cell, _row(run_id, trials.get(point.scope_id), point)))
