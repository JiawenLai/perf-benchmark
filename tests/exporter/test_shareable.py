import json
from pathlib import Path
from threading import current_thread, main_thread

import pytest

from perf_benchmark.app.config import load_config
from perf_benchmark.plugins import create_registry
from perf_benchmark.plugins.exporter.shareable import ShareableExporter, parse_settings
from perf_benchmark.plugins.exporter.shareable.redact import redact_text

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).parent / "fixtures" / "shareable_golden.json"
SHA = "739119ea0000abcd739119ea0000abcd739119ea"


class GoldenReader:
    location = "/tmp/results.db"

    def __init__(self, payload=None):
        self.payload = payload if payload is not None else json.loads(FIXTURE.read_text())
        self.calls = []

    def summary(self, run_id):
        assert current_thread() is not main_thread()
        self.calls.append("summary")
        return self.payload["summary"]

    def trials(self, run_id):
        self.calls.append("trials")
        return tuple(self.payload["trials"])

    def measurements(self, run_id, *, scope, scope_id):
        self.calls.append("measurements")
        assert scope == "run" and scope_id == run_id
        return {"evidence": self.payload["evidence"]}

    def metric_windows(self, run_id, *, scope, scope_id):
        self.calls.append("metric_windows")
        assert scope == "trial"
        return tuple(self.payload["windows"][scope_id])

    def metric_points(self, run_id, *, scope, scope_id, window, names=None):
        self.calls.append(("metric_points", window, tuple(names or ())))
        points = self.payload["metrics"][scope_id][window]
        if names is None:
            return points
        return {name: points[name] for name in names if name in points}

    def request_page(self, *args, **kwargs):
        raise AssertionError("shareable report must not read requests")

    def iter_turn_records(self, *args, **kwargs):
        raise AssertionError("shareable report must not read turns")

    def iter_attempt_records(self, *args, **kwargs):
        raise AssertionError("shareable report must not read attempts")

    def iter_summary_records(self, *args, **kwargs):
        raise AssertionError("shareable report must not dump summary records")

    def sweep_records(self, *args, **kwargs):
        raise AssertionError("shareable report must not read sweep debug")

    def read_updates(self, *args, **kwargs):
        raise AssertionError("shareable report must not scan updates")

    def grouped_metrics(self, *args, **kwargs):
        raise AssertionError("shareable report must not read grouped debug")

    def metric_series(self, *args, **kwargs):
        raise AssertionError("shareable report must not read series")

    def comparison_points(self, *args, **kwargs):
        raise AssertionError("shareable report must not read comparison points")


def _marker(text, title):
    heading = f"## {title}"
    if heading in text:
        return heading
    return f"<h2>{title}</h2>"


def _slo(text):
    return text.split(_marker(text, "SLO"), 1)[1]


def _before_slo(text):
    return text.split(_marker(text, "SLO"), 1)[0]


async def _export(tmp_path, stage_context, reader=None):
    reader = reader or GoldenReader()
    result = await ShareableExporter(parse_settings({"output": "out"})).export(
        "run-golden", reader, stage_context("exporter")
    )
    markdown = tmp_path / "out" / "report.md"
    html = tmp_path / "out" / "report.html"
    return reader, result, markdown.read_text(), html.read_text(), markdown, html


def test_shareable_settings_reject_unknown_and_blank_output():
    with pytest.raises(ValueError, match="unknown shareable exporter settings"):
        parse_settings({"grafana_url": "http://example"})
    with pytest.raises(ValueError, match="nonempty path"):
        parse_settings({"output": "  "})
    assert parse_settings({}).output == "shareable-report"


@pytest.mark.parametrize(
    ("raw", "forbidden", "required"),
    [
        ("https://alice:s3cret@example.com/v1", "s3cret", "https://example.com/v1"),
        ("https://alice@example.com/v1", "alice@", "https://example.com/v1"),
        ("see /home/alice/models/tokenizer", "/home/alice", "[REDACTED_PATH]"),
        (r"C:\Users\alice\warmup-secrets.txt", "warmup-secrets", "[REDACTED_PATH]"),
        ("file:///tmp/results.db", "/tmp/results.db", "file://[REDACTED_PATH]"),
        ("model sk-testkey-ABCDEFGH12345678", "sk-testkey-ABCDEFGH12345678", "[REDACTED_KEY]"),
        ("Authorization: Bearer super-token", "super-token", "Bearer [REDACTED]"),
        ("api_key=abcd1234", "abcd1234", "api_key=[REDACTED]"),
        ("id AKIAIOSFODNN7EXAMPLE", "AKIAIOSFODNN7EXAMPLE", "[REDACTED_KEY]"),
        (
            "-----BEGIN PRIVATE KEY-----\nsecret\n-----END PRIVATE KEY-----",
            "secret",
            "[REDACTED_KEY]",
        ),
        (SHA, "", SHA),
    ],
)
def test_default_redaction_rules(raw, forbidden, required):
    cleaned = redact_text(raw)
    if forbidden:
        assert forbidden not in cleaned
    assert required in cleaned


async def test_golden_sample_renders_markdown_and_html(tmp_path, stage_context):
    _reader, result, markdown, html, markdown_path, html_path = await _export(tmp_path, stage_context)
    assert result.outputs[0].location == str(markdown_path)
    assert result.outputs[1].location == str(html_path)
    assert result.outputs[0].format == "markdown"
    assert result.outputs[1].format == "html"
    assert markdown.index("## Summary") < markdown.index("## Core metrics")
    assert markdown.index("## Core metrics") < markdown.index("## Experiment conditions")
    assert markdown.index("## Experiment conditions") < markdown.index("## SLO")
    assert "| TTFT | s | available | 0.12 | 0.18 | 0.21 | 0.35 | n/a |" in markdown
    assert "| ITL | ms | available | 8.5 | 12 | 15 | 22 | n/a |" in markdown
    assert "| Request throughput | req/s | available | n/a | n/a | n/a | n/a | 3.5 |" in markdown
    assert "| Output throughput | tok/s | available | n/a | n/a | n/a | n/a | 40 |" in markdown
    assert "| Goodput | req/s | available | n/a | n/a | n/a | n/a | 2.25 |" in markdown
    assert "| succeeded | 98 | available |" in markdown
    assert "| failed | 2 | available |" in markdown
    for text in (markdown, html):
        assert "shareable-v1" in text
        assert "acme-model [REDACTED_KEY]" in text
        assert "openai-chat, streaming" in text
        assert "closed-loop constant ramp 10s / hold 110s" in text
        assert "overall" in text
        assert "Run succeeded: 98 succeeded, 2 failed. SLO thresholds are PENDING." in text
        for value in ("0.12", "0.18", "0.21", "0.35", "8.5", "3.5", "40", "2.25", "98", "120.5"):
            assert value in text
        assert SHA in text
        assert "tok-fp-9f3a" in text
        assert "recipe=corpus-recipe-7 [REDACTED_PATH] [REDACTED_PATH]" in text
        assert "loader=hf-datasets" in text
        assert "executor=openai-chat" in text
        assert "scheduler=turn-closed-loop" in text
        assert "recipe_id=recipe-sharegpt-v1" in text
        assert "target_concurrency=8" in text
        assert "120.5 s" in text
        assert "warmup_requests=4" in text
        assert "https://10.1.2.3/v1" in text
        assert "A/B comparison layout is deferred" in text
        assert "does not replace the Observation workbench" in text
        slo = _slo(text)
        for planted in ("0.12", "0.18", "0.21", "0.35", "8.5", "2.25", "3.5", "98", "120.5", "9.99"):
            assert planted not in slo
        assert slo.count("PENDING") >= 16
        assert "TBD" in slo


        for secret in (
            "sk-testkey-ABCDEFGH12345678",
            "sk-param-SHOULDNOTAPPEAR1234",
            "sk-should-not-leak-ABCDEFGH",
            "s3cret",
            "alice",
            "/home/alice",
            "warmup-secrets",
            "PRIVATE_ERROR",
            "PRIVATE_TRIAL_ERROR",
            "PRIVATE_METADATA",
            "PRIVATE_SOURCE_DUMP",
            "PRIVATE_GRAPH",
            "BATCH-AXIS-SECRET",
            "results.db",
            "9.99",
        ):
            assert secret not in text
    assert 'id="summary"' in html and 'id="core-metrics"' in html
    assert 'id="experiment-conditions"' in html and 'id="slo"' in html
    assert "<script" not in html
    assert "application/json" not in html
    assert "result-page" not in html


async def test_shareable_summarizes_cache_warmup_from_trial_metadata(tmp_path, stage_context):
    reader = GoldenReader()
    reader.payload["trials"][0]["metadata"] = {"preparation": {"cache_warmup": {
        "source": "token_prefix", "status": "failed", "target_scope": "initial_cycle_0",
        "selected_sessions": 8, "planned_requests": 2, "attempted_requests": 2,
        "succeeded_requests": 1, "prefix_tokens": 128, "backend_verification": "unverified",
        "failure_reason": "PRIVATE unstructured details", "request_headers": "PRIVATE headers",
    }}}
    _, _, markdown, html, _, _ = await _export(tmp_path, stage_context, reader)
    for report in (markdown, html):
        for value in ("Cache warmup", "token_prefix", "failed", "initial_cycle_0", "8 selected sessions",
                      "1 succeeded / 2 attempted / 2 planned", "128 prefix tokens", "backend unverified",
                      "cold-start theoretical hit rate does not apply"):
            assert value in report
        assert "PRIVATE" not in report


async def test_goodput_row_is_omitted_when_the_metric_is_absent(tmp_path, stage_context):
    payload = json.loads(FIXTURE.read_text())
    del payload["metrics"]["trial-1"]["overall"]["goodput_rate"]
    _reader, _result, markdown, html, *_rest = await _export(
        tmp_path, stage_context, GoldenReader(payload)
    )
    assert "| Goodput |" not in _before_slo(markdown)
    assert "| Goodput | value | PENDING | PENDING |" in _slo(markdown)
    assert "Goodput" not in _before_slo(html)
    assert "<td>Goodput</td>" in _slo(html)
    assert "<td>PENDING</td>" in _slo(html)
    assert "Request throughput" in _before_slo(markdown)


async def test_redaction_and_sections_survive_html_escaping(tmp_path, stage_context):
    payload = json.loads(FIXTURE.read_text())
    payload["summary"]["name"] = "<script>alert(1)</script>"
    _reader, _result, markdown, html, *_rest = await _export(
        tmp_path, stage_context, GoldenReader(payload)
    )
    assert "<script>alert(1)</script>" in markdown
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script>" not in html


async def test_multiple_trials_keep_the_single_run_template(tmp_path, stage_context):
    payload = json.loads(FIXTURE.read_text())
    second = json.loads(json.dumps(payload["trials"][0]))
    second["trial_id"] = "trial-2"
    second["name"] = "other-trial"
    second["comparison"]["axis_value"] = "SECOND-AXIS-SECRET"
    payload["trials"].append(second)
    payload["windows"]["trial-2"] = payload["windows"]["trial-1"]
    payload["metrics"]["trial-2"] = payload["metrics"]["trial-1"]
    _reader, _result, markdown, html, *_rest = await _export(
        tmp_path, stage_context, GoldenReader(payload)
    )
    for text in (markdown, html):
        assert "other-trial" in text
        assert "https://10.1.2.3/v1" in text
        assert "SECOND-AXIS-SECRET" not in text
        assert "BATCH-AXIS-SECRET" not in text
        assert "A/B comparison layout is deferred" in text
        assert "no cross-trial delta is computed" in text
        assert "196 succeeded, 4 failed across 2 trials" in text


async def test_reader_failure_keeps_existing_files(tmp_path, stage_context):
    class Broken(GoldenReader):
        def metric_points(self, *args, **kwargs):
            raise RuntimeError("summary unavailable")

    directory = tmp_path / "out"
    directory.mkdir()
    markdown = directory / "report.md"
    html = directory / "report.html"
    markdown.write_text("keep-md\n")
    html.write_text("keep-html\n")
    exporter = ShareableExporter(parse_settings({"output": "out"}))
    with pytest.raises(RuntimeError, match="summary unavailable"):
        await exporter.export("run-golden", Broken(), stage_context("exporter"))
    assert markdown.read_text() == "keep-md\n"
    assert html.read_text() == "keep-html\n"
    assert not list(directory.glob(".shareable-*"))


@pytest.mark.parametrize("suffix", ["", "-wal", "-shm"])
async def test_export_preserves_database_and_sidecars(tmp_path, stage_context, suffix):
    database = tmp_path / "results.db"
    target = tmp_path / ("results.db" + suffix)
    target.write_bytes(b"existing-result-file")
    reader = GoldenReader()
    reader.location = str(database)
    exporter = ShareableExporter(parse_settings({"output": str(target)}))
    with pytest.raises(ValueError, match="must not replace"):
        await exporter.export("run-golden", reader, stage_context("exporter"))
    assert target.read_bytes() == b"existing-result-file"


async def test_non_terminal_run_is_rejected(tmp_path, stage_context):
    payload = json.loads(FIXTURE.read_text())
    payload["summary"]["status"] = "running"
    with pytest.raises(ValueError, match="terminal Run"):
        await _export(tmp_path, stage_context, GoldenReader(payload))


def test_example_wires_shareable_after_console():
    config, _base = load_config(ROOT / "examples/shareable/export.yaml")
    bindings = create_registry().bind_pipeline(config["pipeline"])
    names = tuple(binding.name for binding in bindings["exporter"].bindings)
    assert names == ("console", "shareable")
    settings = bindings["exporter"].bindings[1].settings
    assert settings.output == "results/shareable-report"
