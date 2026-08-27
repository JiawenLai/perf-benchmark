"""HTML layout owned by the html-exporter Delivery Plugin."""

from __future__ import annotations

import html
from itertools import groupby
from pathlib import Path

from perf_benchmark.results.reports import (
    ComparisonReport,
    ReportQueryService,
    _comparison_statistic_key,
)
from perf_benchmark.results.reporting.html import render_trial_html
from perf_benchmark.results.run_status import audit_notice


def render_html(service: ReportQueryService, trial_id: str, output: Path) -> None:
    output.write_text(render_trial_html(service.load_trial(trial_id)), encoding="utf-8")


def render_comparison_html(report: ComparisonReport, output: Path, title: str | None) -> None:
    with output.open("w", encoding="utf-8") as stream:
        stream.writelines(_comparison_html_chunks(report, title))


def _comparison_html_chunks(report: ComparisonReport, title: str | None = None):
    yield from _comparison_statistics_html_chunks(report, title)


def _comparison_statistics_html_chunks(report: ComparisonReport, title: str | None = None):
    page_title = title or "Benchmark comparison"
    run_headers = "".join(f"<th>{html.escape(run_id)}</th>" for run_id in report.run_ids)
    yield f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(page_title)}</title>
<style>
body{{margin:0;padding:24px;color:#263238;background:#f4f6f8;font:13px/1.45 system-ui,sans-serif}}
h1{{margin:0 0 6px;color:#174a68;font-size:24px;letter-spacing:0}}p{{color:#667085}}
input{{width:min(420px,100%);margin:12px 0;padding:9px 11px;border:1px solid #aebbc6;border-radius:6px}}
.wrap{{overflow:auto;border:1px solid #dfe5ec;background:#fff}}
table{{width:100%;border-collapse:collapse}}th,td{{padding:8px 9px;border:1px solid #e5eaf0;white-space:nowrap;text-align:right}}
th{{position:sticky;top:0;color:#fff;background:#174a68}}th:nth-child(-n+7),td:nth-child(-n+7){{text-align:left}}
tbody tr:nth-child(even){{background:#f8fafc}}code{{font-size:11px}}.audit{{padding:10px;color:#8a1c1c;background:#ffebee}}
</style></head><body><h1>{html.escape(page_title)}</h1>
<p>{len(report.run_ids)} runs · first run is the comparison baseline · all metric points are shown</p>
{audit_notice(report.run_ids, report.run_statuses)}
    <input id="filter" type="search" placeholder="Filter workload, window, metric or statistic">"""
    scopes = (
        ("sweep-point", "Point Summary / Sweep Point robust evidence"),
        ("trial", "Trial Statistics"),
    )
    for selected_scope, heading in scopes:
        opened = False
        selected = (item for item in report.statistics if item.scope == selected_scope)
        for key, items in groupby(selected, key=_comparison_statistic_key):
            if not opened:
                opened = True
                yield (
                    f'<h2>{heading}</h2><div class="wrap"><table><thead><tr>'
                    f"<th>Workload</th><th>Configuration</th><th>Point / Trial</th>"
                    f"<th>Window</th><th>Metric</th><th>Statistic</th><th>Unit</th>"
                    f"{run_headers}</tr></thead><tbody>"
                )
            kind, config, _scope, window, metric, statistic, unit, *_identity = key
            values = {item.run_id: item for item in items}
            cells = "".join(
                f"<td>{'unavailable' if values.get(run_id) is None or values[run_id].value is None else html.escape(f'{values[run_id].value:.6g}')}</td>"
                for run_id in report.run_ids
            )
            identities = " / ".join(
                f"{run_id}: {item.scope_id if item.scope == 'sweep-point' else item.trial_id}"
                for run_id in report.run_ids
                if (item := values.get(run_id)) is not None
            )
            search = html.escape(" ".join((*key, identities)).casefold())
            yield (
                f'<tr data-search="{search}"><td>{html.escape(kind)}</td>'
                f"<td><code>{html.escape(config)}</code></td>"
                f"<td>{html.escape(identities)}</td><td>{html.escape(window)}</td>"
                f"<td>{html.escape(metric)}</td><td>{html.escape(statistic)}</td>"
                f"<td>{html.escape(unit)}</td>{cells}</tr>"
            )
        if opened:
            yield "</tbody></table></div>"
    yield """<script>
const input=document.getElementById('filter');input.addEventListener('input',()=>{const q=input.value.trim().toLowerCase();document.querySelectorAll('tbody tr[data-search]').forEach(row=>row.hidden=q&&!row.dataset.search.includes(q));});
</script></body></html>"""


__all__ = ["render_comparison_html", "render_html"]
