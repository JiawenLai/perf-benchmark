"""Real HTTP/standard Metrics/SQLite evidence; search decisions use controlled unit tests."""
import asyncio
import json
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from perf_benchmark.app.config import load_config
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader


EXAMPLE = Path(__file__).resolve().parents[2] / "examples/openqa-rps-slo.yaml"


def config_for(tmp_path, tokenizer_path, base_url):
    source = tmp_path / "openqa.jsonl"
    source.write_text(json.dumps({"id": "one", "question": "hello", "chatgpt_answers": ["ok"]}) + "\n")
    config, base = load_config(EXAMPLE)
    config["logging"] = {"level": "WARNING"}
    pipeline = config["pipeline"]
    pipeline["loader"]["settings"]["data_files"] = [str(source)]
    pipeline["normalization"]["settings"]["tokenizer_path"] = str(tokenizer_path)
    pipeline["executor"]["settings"].update(base_url=base_url, model="mock")
    pipeline["saver"]["settings"]["path"] = str(tmp_path / "rps.sqlite")
    settings = pipeline["scheduler"]["settings"]
    settings.update(repetitions=1, stop={"duration_s": 0.6}, max_pending_requests=64)
    settings["sweep"].update(
        search={"min": 20.5, "max": 41, "initial": 20.5, "resolution": 1, "max_trials": 8, "timeout_s": 30},
        # Short functional test, not a client-capacity or tail-latency benchmark.
        validity={"min_duration_s": 0.1, "max_scheduler_lag_ms": 10000, "load_tolerance_ratio": 0.2},
        slo={"window": "overall", "min_samples": 2,
             "rules": [{"metric": "e2e", "statistic": "p99", "op": "le", "value": "10s"}]},
    )
    return config, base


@pytest.mark.parametrize("missing", [
    ("min_duration_s",), ("max_scheduler_lag_ms",), ("load_tolerance_ratio",),
    ("min_duration_s", "max_scheduler_lag_ms", "load_tolerance_ratio"),
])
@pytest.mark.parametrize("scheduler", ["turn-open-loop", "session-open-loop"])
async def test_missing_validity_fails_before_resources(tmp_path, tokenizer_path, monkeypatch, missing, scheduler):
    config, base = config_for(tmp_path, tokenizer_path, "http://127.0.0.1:1")
    config["pipeline"]["scheduler"]["plugin"] = scheduler
    if scheduler == "session-open-loop":
        config["pipeline"]["scheduler"]["settings"].update(session_rate=10, max_pending_sessions=64)
    validity = config["pipeline"]["scheduler"]["settings"]["sweep"]["validity"]
    for name in missing:
        validity.pop(name)

    def unexpected_run(*args, **kwargs):
        raise AssertionError("Run resources created before scheduler configuration was validated")

    monkeypatch.setattr("perf_benchmark.pipeline.coordinator.Run", unexpected_run)
    with pytest.raises(ValueError) as error:
        await Coordinator().execute(config, base_dir=base)
    assert "requires sweep.validity fields:" in str(error.value)
    assert all(name in str(error.value) for name in missing)
    assert not (tmp_path / "rps.sqlite").exists()


@pytest.mark.parametrize("scenario,expected", [
    ("pass", "upper_limit_passed"),
    ("slo_failure", "no_feasible_point"),
    ("client_limited", "indeterminate"),
])
async def test_rps_search_preserves_committed_evidence(tmp_path, tokenizer_path, scenario, expected):
    received = []

    async def complete(request):
        received.append(await request.json())
        if scenario == "client_limited":
            await asyncio.sleep(0.25)
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n')
        await response.write(
            b'data: {"choices":[{"delta":{},"finish_reason":"stop"}],'
            b'"usage":{"prompt_tokens":1,"completion_tokens":1,"total_tokens":2}}\n\n'
        )
        await response.write(b"data: [DONE]\n\n")
        return response

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    async with TestServer(app) as server:
        config, base = config_for(tmp_path, tokenizer_path, str(server.make_url("")).rstrip("/"))
        settings = config["pipeline"]["scheduler"]["settings"]
        if scenario != "pass":
            # Every measured response takes positive time, so this SLO fails without a timing race.
            settings["sweep"]["slo"]["rules"][0]["value"] = "0s"
        if scenario == "client_limited":
            settings["max_concurrency"] = 1
        run = await Coordinator().execute(config, base_dir=base)

    reader = SQLiteResultReader(Path(run.artifacts["database"]))
    records = reader.sweep_records(run.id)
    assert records[-1].status == expected
    assert records[0].definition["axis"] == "request_rate"
    assert records[0].definition["repetitions"] == 1
    trials = reader.trials(run.id)
    assert trials and received
    assert all(trial["execution_status"] == "succeeded" for trial in trials)
    assert all(trial["comparison"]["axis_name"] == "request_rate" for trial in trials)
    assert all(trial["comparison"]["axis_unit"] == "req/s" for trial in trials)
    assert trials[0]["comparison"]["axis_value"] == 20.5
    assert all(trial["validity_requirements"]["min_samples"] == 2 for trial in trials)

    turns = tuple(reader.iter_turn_records(run.id))
    attempts = tuple(reader.iter_attempt_records(run.id))
    assert len(turns) == len(attempts) == len(received) == reader.summary(run.id)["turn_count"]
    assert all(row["status"] == "succeeded" for row in attempts)
    assert all(row["status"] == "succeeded" for row in turns)
    assert all(body["stream"] is True and body["model"] == "mock" for body in received)

    evidence = [record for record in records if record.checks]
    by_id = {trial["trial_id"]: trial for trial in trials}
    for record in evidence:
        trial = by_id[record.trial_ids[0]]
        validity = record.validity[0]
        assert validity.status == trial["validity"]["status"]
        assert validity.reasons == tuple(trial["validity"]["reasons"])
        assert record.checks[0].value is not None and record.checks[0].value > 0
        stored = reader.metric_points(run.id, scope="trial", scope_id=trial["trial_id"], window="overall")
        assert record.checks[0].value == stored["e2e"]["statistics"]["p99"]
        assert trial["load_profile"]["target_request_rate"] == record.value
        assert trial["scheduling"]["completed_attempts"] == trial["turn_count"]

    if scenario == "client_limited":
        assert len(trials) == 1
        assert records[-1].lower is None and records[-1].upper is None
        assert all(record.status == "indeterminate" for record in evidence)
        assert all(record.checks[0].status == "fail" for record in evidence)
        assert "client_request_admission_pressure_outside_tolerance" in evidence[0].validity[0].reasons
        observations = {key: value for key, value, unit in evidence[0].validity[0].observations}
        assert observations["request_admitted_ratio"] < 0.8
    else:
        assert all(trial["validity"]["status"] == "pass" for trial in trials)
        assert all(record.status == ("pass" if scenario == "pass" else "fail") for record in evidence)
        assert any(record.phase == "confirm" for record in evidence)
        assert records[-1].lower == (41 if scenario == "pass" else None)
        assert records[-1].upper == (20.5 if scenario == "slo_failure" else None)
