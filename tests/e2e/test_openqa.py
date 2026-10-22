from __future__ import annotations

import json
import os
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark.app.config import load_config
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.plugins.metrics.standard.catalog import METRIC_CATALOG
from perf_benchmark.plugins.metrics.standard.windows import WINDOW_ORDER
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def isolated_result_sealing(tmp_path, monkeypatch):
    from perf_benchmark.plugins.saver.sqlite import archive

    directory = tmp_path / "sealing-coordination"
    directory.mkdir()
    # Other local writers intentionally defer sealing; these tests require a sealed result.
    monkeypatch.setattr(archive, "_sealing_root", lambda: directory)


@pytest.mark.parametrize("search_mode", [False, True])
@pytest.mark.parametrize("config_name", ["openqa-ollama.yaml", "openqa-non-stream.yaml"])
async def test_openqa_example_with_mock_openai(tmp_path, tokenizer_path, config_name, search_mode) -> None:
    requests = []
    sensitive = "SENSITIVE_PROMPT_BODY"

    async def complete(request):
        requests.append(await request.json())
        if not requests[-1]["stream"]:
            return web.json_response({
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 21, "completion_tokens": 2, "total_tokens": 23},
            })
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n')
        await response.write(
            b'data: {"choices":[{"delta":{},"finish_reason":"stop"}],'
            b'"usage":{"prompt_tokens":21,"completion_tokens":2,"total_tokens":23}}\n\n'
        )
        await response.write(b"data: [DONE]\n\n")
        return response

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    source = tmp_path / "openqa.jsonl"
    source.write_text(
        "".join(
            json.dumps(
                {
                    "id": f"sample-{index}",
                    "question": " ".join([sensitive] * 21),
                    "chatgpt_answers": ["short answer"],
                    "human_answers": [],
                }
            )
            + "\n"
            for index in range(10)
        )
    )
    config, base_dir = load_config(PROJECT_ROOT / "examples" / config_name)
    config["observation"] = {"enabled": False}
    config["logging"] = {"level": "WARNING", "stream": "stderr"}
    config["pipeline"]["loader"]["settings"]["data_files"] = [str(source)]
    config["pipeline"]["normalization"]["settings"]["tokenizer_path"] = str(tokenizer_path)
    config["pipeline"]["executor"]["settings"]["base_url"] = str(server.make_url("")).rstrip("/")
    config["pipeline"]["executor"]["settings"]["model"] = "mock"
    sweep: dict[str, object] = {"axis": "max_concurrency", "values": [1, 2]}
    if search_mode:
        sweep = {
            "axis": "max_concurrency",
            "search": {"min": 1, "max": 2, "initial": 1, "resolution": 1,
                       "max_trials": 10, "timeout_s": 60},
            "slo": {"rules": [{"metric": "e2e", "statistic": "am", "op": "le", "value": "1h"}]},
        }
    sweep["validity"] = {"min_duration_s": 0.000001, "max_scheduler_lag_ms": 10000, "load_tolerance_ratio": 0.99}
    config["pipeline"]["scheduler"] = {
        "plugin": "turn-closed-loop",
        "settings": {
            "sweep": sweep, "repetitions": 2,
            "stop": {"session_count": 10}, "on_exhausted": "error",
        },
    }
    config["pipeline"]["metrics"]["settings"] = {
        "steady": {"min_ratio": 0.9, "min_duration_s": 0.000001}
    }
    config["pipeline"]["saver"]["settings"]["path"] = str(tmp_path / "openqa.db")
    try:
        run = await Coordinator().execute(config, base_dir=base_dir)
    finally:
        await server.close()

    reader = SQLiteResultReader(Path(run.artifacts["database"]))
    assert run.status == "succeeded"
    from perf_benchmark.plugins.saver.sqlite import SQLiteSaver
    sealed = SQLiteSaver.open_reader(run.artifacts['database'])
    assert sealed.path.is_dir()
    stages = sealed.measurements(run.id, scope='run', scope_id=run.id)['stages']
    assert stages['exporter']['status'] == 'completed'
    assert sealed.info['observation_enabled'] is False
    from perf_benchmark.app.results.queries import query_run
    assert query_run(sealed, run.id, 'run', {})['items'][0]['observation_enabled'] is False
    curve = query_run(sealed, run.id, 'series', {'metric': 'workload_rps'})
    assert curve['state'] != 'clock_not_observed'
    assert tuple(sealed.iter_summary_records(run.id)) == tuple(reader.iter_summary_records(run.id))
    summary = reader.summary(run.id)
    trial_count = 6 if search_mode else 4
    assert summary["trial_count"] == trial_count
    assert summary["session_count"] == trial_count * 10
    assert summary["turn_count"] == trial_count * 10
    requests_page = query_run(sealed, run.id, 'requests', {})
    assert requests_page['total'] == trial_count * 10
    detail_page = query_run(sealed, run.id, 'attempts', {'turn_id': requests_page['items'][0]['turn_id']})
    assert detail_page['total'] == 1
    assert summary["metric_count"] > 0
    assert len(requests) == trial_count * 10
    trials = reader.trials(run.id)
    for trial in trials:
        windows = reader.metric_windows(run.id, scope="trial", scope_id=trial["trial_id"])
        assert {w["window"] for w in windows if not w["window"].startswith("timeline:")} == set(WINDOW_ORDER)
        assert next(w for w in windows if w["window"] == "hold")["unavailable_reason"] == "load_not_configured"
        assert any(w["window"].startswith("timeline:") for w in windows)
    overall = reader.metric_points(
        run.id,
        scope="trial",
        scope_id=trials[0]["trial_id"],
        window="overall",
    )
    assert set(overall) == set(METRIC_CATALOG)
    assert overall["offered"]["statistics"]["value"] == 10
    assert overall["admitted"]["statistics"]["value"] == 10
    assert len(reader.comparison_points(run.id)) == (3 if search_mode else 2)
    repeated = reader.metric_points(
        run.id,
        scope="comparison",
        scope_id=reader.comparison_points(run.id)[0]["group_id"],
        window="overall",
        names={"ttft"},
    )
    if config_name == "openqa-ollama.yaml":
        assert "p50_median" in repeated["ttft"]["statistics"]
        assert run.event_counts["request.first_output"] == trial_count * 10
    else:
        assert all(
            body["stream"] is False and body["temperature"] == 0.1 and body["think"] is False
            and "stream_options" not in body
            for body in requests
        )
        assert run.event_counts["trial.before_start"] == trial_count
        assert all(trial["parameters"]["request_parameters"] == {
            "temperature": 0.1, "think": False,
        } for trial in trials)
        assert config["pipeline"]["executor"]["settings"]["stream"] is False
        assert "request.first_output" not in run.event_counts
        assert {row["measurements"]["response_mode"] for row in tuple(reader.iter_attempt_records(run.id))} == {
            "non_stream"
        }
    search_records = reader.sweep_records(run.id)
    assert search_records[-1].status == ("upper_limit_passed" if search_mode else "completed")
    if search_mode:
        evidence = [c for r in search_records for c in r.checks]
        assert len(evidence) == trial_count
        assert all(c.rule.threshold == 3600 and c.rule.unit == "s" and c.status == "pass" for c in evidence)
        for check in evidence:
            stored = reader.metric_points(run.id, scope="trial", scope_id=check.trial_id, window="overall")
            assert check.value == stored["e2e"]["statistics"]["am"]
    assert run.event_counts["run.completed"] == 1
    assert not hasattr(run, "events")
    database_bytes = Path(run.artifacts["database"]).read_bytes()
    assert sensitive.encode() not in database_bytes
    assert str(source).encode() not in database_bytes


@pytest.mark.real_e2e
@pytest.mark.parametrize(
    "config_name,expected_turns",
    [("openqa-ollama.yaml", 30), ("openqa-non-stream.yaml", 10)],
)
@pytest.mark.skipif(
    os.getenv("PERF_BENCHMARK_REAL_E2E") != "1",
    reason="set PERF_BENCHMARK_REAL_E2E=1 to use local Ollama",
)
async def test_openqa_example_with_real_ollama(tmp_path, config_name, expected_turns) -> None:
    config, base_dir = load_config(PROJECT_ROOT / "examples" / config_name)
    config["pipeline"]["saver"]["settings"]["path"] = str(tmp_path / "openqa-real.db")
    run = await Coordinator().execute(config, base_dir=base_dir)
    reader = SQLiteResultReader(Path(run.artifacts["database"]))
    assert run.status == "succeeded"
    assert reader.summary(run.id)["turn_count"] == expected_turns
    if config_name == "openqa-non-stream.yaml":
        assert {row["measurements"]["response_mode"] for row in tuple(reader.iter_attempt_records(run.id))} == {
            "non_stream"
        }


async def test_archive_failure_keeps_committed_run_truth(tmp_path, tokenizer_path, monkeypatch):
    import pyarrow.parquet as pq
    from perf_benchmark.core.errors import ResultArchiveError
    from perf_benchmark.plugins.saver.sqlite.archive import archive_path
    def disk_full(*args, **kwargs):
        raise OSError('fixture disk full')
    monkeypatch.setattr(pq, 'ParquetWriter', disk_full)
    with pytest.raises(ResultArchiveError, match='disk full'):
        await test_openqa_example_with_mock_openai(tmp_path, tokenizer_path, 'openqa-non-stream.yaml', False)
    path = tmp_path / 'openqa.db'
    reader = SQLiteResultReader(path)
    run_id = reader.run_ids()[0]
    assert reader.run_record(run_id).status == 'succeeded'
    assert reader.summary(run_id)['turn_count'] == 40
    assert reader.measurements(run_id, scope='run', scope_id=run_id)['stages']['exporter']['status'] == 'completed'
    assert not archive_path(path).exists()
