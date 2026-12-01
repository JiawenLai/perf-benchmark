import json
from pathlib import Path

from perf_benchmark.plugins.metrics.standard import agentx, aisbench
from perf_benchmark.plugins.metrics.standard.aisbench.calculator import (
    COMMON_UNITS,
    REQUEST_UNITS,
    STATISTICS,
)
from perf_benchmark.plugins.metrics.standard.catalog import METRIC_CATALOG
from perf_benchmark.plugins.metrics.standard.distributions import REPETITION_STATISTICS
from perf_benchmark.plugins.metrics.standard.goodput import serving_goodput_points
from perf_benchmark.plugins.metrics.standard.windows import WINDOW_ORDER


ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs" / "site"
LABELS = json.loads((ROOT / "perf_benchmark/app/result_labels.json").read_text(encoding="utf-8"))


def formula_rows(source):
    rows = {}
    for line in source.splitlines():
        if not line.startswith("| "):
            continue
        key, *columns = (cell.strip() for cell in line.strip("|").split("|"))
        if "`" in key:
            label, code, _ = key.split("`", 2)
            rows[code] = (label.strip(), columns)
    return rows


def test_docs_cover_standard_metrics_and_serving_goodput():
    goodput = serving_goodput_points(
        "trial",
        "overall",
        [],
        {"ttft": 1, "tpot": 1, "e2el": 1},
        1.0,
    )
    units = {metric.name: metric.unit for metric in METRIC_CATALOG.values()}
    units.update({point.metric: point.unit for point in goodput})
    source = (DOCS / "metric-formulas.md").read_text(encoding="utf-8")
    assert goodput[0].formula_version in source
    rows = formula_rows(source)
    assert {code: cells[0].strip("`") for code, (_, cells) in rows.items()} == units
    for code, (label, (_, formula, explanation)) in rows.items():
        assert label == LABELS["metrics"][code], code
        assert formula and explanation, code


def test_docs_cover_all_report_statistics_and_windows():
    source = (DOCS / "statistic-formulas.md").read_text(encoding="utf-8")
    standard, repetition = source.split("## 跨轮重复统计", 1)
    rows = formula_rows(standard)
    for code in {stat for metric in METRIC_CATALOG.values() for stat in metric.statistics}:
        _, (label, formula, explanation) = rows[code]
        assert label == LABELS["statistics"][code], code
        assert formula and explanation, code
    assert set(REPETITION_STATISTICS) <= formula_rows(repetition).keys()

    windows = formula_rows((DOCS / "metrics.md").read_text(encoding="utf-8"))
    for code in WINDOW_ORDER:
        assert windows[code][1][0] == LABELS["windows"][code], code

    sources = (DOCS / "metric-profiles.md").read_text(encoding="utf-8")
    assert aisbench.FORMULA_VERSION in sources
    assert agentx.FORMULA_VERSION in sources
    profiles = formula_rows(sources)
    units = {**REQUEST_UNITS, **COMMON_UNITS, **{m.name: m.unit for m in agentx.METRICS}}
    for code, unit in units.items():
        label, (documented_unit, formula, explanation) = profiles[code]
        assert label == LABELS["metrics"][code], code
        assert documented_unit == f"`{unit}`", code
        assert formula and explanation, code
    for code in (*STATISTICS, "N", "value"):
        assert profiles[code][0] == LABELS["statistics"][code], code
    for code in aisbench.WINDOWS:
        assert profiles[code][0] == LABELS["windows"][code], code
    assert f'{LABELS["windows"][agentx.WINDOW]}（`{agentx.WINDOW}`）' in sources
