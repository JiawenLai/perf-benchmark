import json
import re
from threading import current_thread, main_thread
from dataclasses import asdict
from typing import cast

from perf_benchmark.pipeline.contracts.results import RequestSnapshot, TurnSnapshot

from perf_benchmark.core.models import RequestMeasurements, TurnMeasurements

import pytest

from perf_benchmark.pipeline.contracts import (
    ResultChange,
    ResultCursor,
    ResultPage,
    RunRecord,
    TurnResultRecord,
)
from perf_benchmark.plugins.exporter.html import HtmlExporter, parse_settings


class PagedReader:
    location = "/tmp/results.db"

    def measurements(self, run_id, **kwargs):
        return {}

    def trials(self, run_id):
        return ()

    def summary(self, run_id):
        assert current_thread() is not main_thread()
        return {"name": "<script>alert(1)</script>", "status": "succeeded"}

    def read_changes(self, cursor=None, limit=500):
        assert current_thread() is not main_thread()
        assert limit == 500
        start = cursor.sequence if cursor else 0
        changes = []
        for index in range(start, min(start + limit, 1202)):
            row = (
                RunRecord("r", "safe", "succeeded", "", None, "", "", "PRIVATE_ERROR", {})
                if index == 0
                else TurnResultRecord(
                    id=str(index),
                    session_id="s",
                    ordinal=index,
                    status="succeeded",
                    started_at="",
                    finished_at="",
                    error="PRIVATE_ERROR",
                    estimated_input_tokens=1,
                    reference_output_tokens=None,
                    requested_output_tokens=2,
                    usage={"cached_tokens": 0, "PRIVATE_USAGE": 123},
                    measurements=cast(TurnSnapshot, asdict(TurnMeasurements(request=RequestMeasurements(started_ns=10**18)))),
                    metrics={},
                    metadata={"prompt": "PRIVATE_BODY", "authorization": "PRIVATE_AUTH"},
                )
            )
            changes.append(ResultChange(index + 1, (str(index),), row, index + 1, "r", "t"))
        return ResultPage(
            tuple(changes), ResultCursor("db", changes[-1].sequence), 1202, "standard-window-v8"
        )


async def test_html_pages_every_record_and_escapes_scripts(tmp_path, stage_context):
    path = tmp_path / "result.html"
    result = await HtmlExporter(parse_settings({"output": str(path)})).export(
        "r", PagedReader(), stage_context("exporter")
    )
    assert result.outputs[0].location == str(path)
    output = path.read_text()
    pages = re.findall(
        r'<script type="application/json" class="result-page">(.*?)</script>', output
    )
    records = [row for page in pages for row in json.loads(page)]
    assert len(pages) == 3 and len(records) == 1202
    assert records[-1]["id"] == "1201"
    assert records[-1]["request"]["started_ns"] == str(10**18)
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in output
    assert all(
        secret not in output
        for secret in ["PRIVATE_ERROR", "PRIVATE_BODY", "PRIVATE_AUTH", "PRIVATE_USAGE"]
    )
    assert "<script src=" not in output and "fetch(" not in output


@pytest.mark.parametrize(
    "url",
    ["javascript:alert(1)", "https://user:password@example.com", "https://host/?token=secret"],
)
def test_report_rejects_unsafe_external_urls(url):
    with pytest.raises(ValueError):
        parse_settings({"grafana_url": url})


@pytest.mark.parametrize("suffix", ["", "-wal", "-shm"])
async def test_report_preserves_database_and_sidecars(tmp_path, stage_context, suffix):
    database = tmp_path / "results.db"
    target = tmp_path / ("results.db" + suffix)
    target.write_bytes(b"existing-result-file")
    reader = PagedReader()
    reader.location = str(database)
    exporter = HtmlExporter(parse_settings({"output": str(target)}))
    with pytest.raises(ValueError, match="must not replace"):
        await exporter.export("r", reader, stage_context("exporter"))
    assert target.read_bytes() == b"existing-result-file"


def test_attempt_decision_timestamps_keep_integer_precision():
    from perf_benchmark.pipeline.contracts import AttemptResultRecord
    from perf_benchmark.plugins.exporter.html.render import projection

    started = 10**18 + 1
    record = AttemptResultRecord(
        turn_id="t",
        session_id="s",
        attempt=1,
        status="cancelled",
        error="PRIVATE_ERROR",
        error_origin="scenario",
        measurements=cast(RequestSnapshot, asdict(RequestMeasurements())),
        usage={},
        metrics={},
        scenario_passed=True,
        trigger_ns=started,
        decision_ns=started + 1,
        applied_ns=started + 2,
        plan={"private": "PRIVATE_PLAN"},
    )
    value = projection(record, "trial")
    assert [value[key] for key in ("trigger_ns", "decision_ns", "applied_ns")] == [
        str(started),
        str(started + 1),
        str(started + 2),
    ]
    assert "PRIVATE" not in json.dumps(value)
