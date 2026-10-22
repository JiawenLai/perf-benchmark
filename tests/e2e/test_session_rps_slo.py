"""Multi-turn request-rate search through HTTP, standard Metrics and SQLite."""
import asyncio
import json
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from perf_benchmark.app.config import load_config
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader
from perf_benchmark.pipeline.scheduling.mechanics import StandardTurnStrategy
from dataclasses import replace
from time import perf_counter_ns


EXAMPLE = Path(__file__).resolve().parents[2] / "examples/sharegpt-recorded-openai.yaml"
SESSION_COUNT = 8
TURNS = 3


def config_for(tmp_path, tokenizer_path, base_url, mode):
    source = tmp_path / "sharegpt.jsonl"
    rows = []
    for index in range(SESSION_COUNT):
        identity, conversation = f"conversation-{index}", []
        for ordinal in range(1, TURNS+1):
            question = f"{identity}/turn-{ordinal}"
            conversation.extend((
                {"from": "human", "value": question},
                {"from": "gpt", "value": "recorded:" + question},
            ))
        rows.append(json.dumps({"id": identity, "conversations": conversation}))
    source.write_text("\n".join(rows) + "\n")
    config, base = load_config(EXAMPLE)
    config.update(logging={"level": "WARNING"}, observation={"enabled": False})
    pipeline = config["pipeline"]
    pipeline["loader"]["settings"]["data_files"] = [str(source)]
    pipeline["normalization"]["settings"].update(
        tokenizer_path=str(tokenizer_path), live_continuation=mode == "live",
    )
    pipeline["selector"] = {"plugin": "all"}
    pipeline["executor"]["settings"].update(base_url=base_url, model="mock", stream=True)
    pipeline["saver"]["settings"]["path"] = str(tmp_path / "session-rps.sqlite")
    pipeline["scheduler"] = {"plugin": "session-open-loop", "settings": {
        "session_rate": 20, "arrival_distribution": "constant",
        "max_pending_sessions": 64, "max_pending_requests": 64,
        "stop": {"session_count": SESSION_COUNT}, "on_exhausted": "error", "repetitions": 1,
        "sweep": {
            "axis": "request_rate",
            "search": {"min": 20, "max": 25, "initial": 20, "resolution": 1,
                       "max_trials": 8, "timeout_s": 30},
            # Short functional tests, not a qualification of client performance.
            "validity": {"min_duration_s": 0.1, "max_scheduler_lag_ms": 10000, "load_tolerance_ratio": 0.2},
            "slo": {"window": "overall", "min_samples": 2,
                    "rules": [{"metric": "e2e", "statistic": "p99", "op": "le", "value": "10s"}]},
        },
    }}
    return config, base


@pytest.mark.parametrize("scenario,mode,expected", [
    ("pass", "recorded", "upper_limit_passed"),
    ("pass", "live", "upper_limit_passed"),
    ("slo_failure", "recorded", "no_feasible_point"),
    ("session_limited", "recorded", "indeterminate"),
    ("request_limited", "recorded", "indeterminate"),
    ("supply_limited", "recorded", "indeterminate"),
    ("session_lag", "recorded", "indeterminate"),
])
async def test_multiturn_rps_search_keeps_both_load_dimensions(tmp_path, tokenizer_path, scenario, mode, expected, monkeypatch):
    received, violations, active, progress = [], [], set(), {}

    if scenario == "session_lag":
        offer_session = StandardTurnStrategy.offer_session

        async def delayed_offer(strategy, session):
            arrival = await offer_session(strategy, session)
            if session.ordinal == 2:
                await asyncio.sleep(0.2)
                return replace(arrival, offered_ns=perf_counter_ns())
            return arrival

        monkeypatch.setattr(StandardTurnStrategy, "offer_session", delayed_offer)

    async def complete(request):
        body = await request.json()
        messages = body["messages"]
        question = messages[-1]["content"]
        identity, step = question.split("/turn-")
        ordinal = int(step)
        if identity in active:
            violations.append((identity, "concurrent Turns"))
        if ordinal == 1:
            progress[identity] = 0
        if progress[identity] != ordinal-1:
            violations.append((identity, "Turn started before previous response completed"))
        active.add(identity)
        received.append(body)
        try:
            if scenario == "request_limited":
                await asyncio.sleep(0.2)
            response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await response.prepare(request)
            payload = {"choices": [{"delta": {"content": "measured:" + question}}]}
            await response.write(("data: " + json.dumps(payload) + "\n\n").encode())
            await response.write(
                b'data: {"choices":[{"delta":{},"finish_reason":"stop"}],'
                b'"usage":{"prompt_tokens":1,"completion_tokens":1,"total_tokens":2}}\n\n'
            )
            await response.write(b"data: [DONE]\n\n")
            await response.write_eof()
            progress[identity] = ordinal
            return response
        finally:
            active.remove(identity)

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    async with TestServer(app) as server:
        config, base = config_for(tmp_path, tokenizer_path, str(server.make_url("")).rstrip("/"), mode)
        settings = config["pipeline"]["scheduler"]["settings"]
        if scenario not in {"pass", "session_lag"}:
            settings["sweep"]["slo"]["rules"][0]["value"] = "0s"
        if scenario == "session_limited":
            settings["max_active_sessions"] = 1
        elif scenario == "request_limited":
            settings["max_concurrency"] = 1
        elif scenario == "supply_limited":
            settings["session_rate"] = 2
        elif scenario == "session_lag":
            settings["sweep"]["validity"]["max_scheduler_lag_ms"] = 100
        run = await Coordinator().execute(config, base_dir=base)

    assert not violations and not active
    assert set(progress.values()) == {TURNS}
    for body in received:
        messages = body["messages"]
        identity, step = messages[-1]["content"].split("/turn-")
        assert body["stream"] is True and body["model"] == "mock"
        assert len(messages) == 2*int(step)-1
        for index, message in enumerate(messages):
            question = f"{identity}/turn-{index//2+1}"
            assert message["role"] == ("user" if index % 2 == 0 else "assistant")
            assert message["content"] == (question if index % 2 == 0 else
                                          ("measured:" if mode == "live" else "recorded:") + question)

    reader = SQLiteResultReader(Path(run.artifacts["database"]))
    records, trials = reader.sweep_records(run.id), reader.trials(run.id)
    assert records[-1].status == expected
    assert records[0].definition["axis"] == "request_rate"
    assert len(received) == len(trials)*SESSION_COUNT*TURNS == reader.summary(run.id)["turn_count"]
    turns, attempts = tuple(reader.iter_turn_records(run.id)), tuple(reader.iter_attempt_records(run.id))
    assert len(turns) == len(attempts) == len(received)
    assert all(row["status"] == "succeeded" for row in (*turns, *attempts))
    by_id = {trial["trial_id"]: trial for trial in trials}
    evidence = [record for record in records if record.checks]
    for record in evidence:
        trial, validity = by_id[record.trial_ids[0]], record.validity[0]
        assert trial["execution_status"] == "succeeded"
        assert trial["comparison"]["axis_name"] == "request_rate"
        assert trial["load_profile"]["target_request_rate"] == record.value
        assert trial["load_profile"]["target_session_rate"] == settings["session_rate"]
        assert trial["scheduling"]["completed_sessions"] == SESSION_COUNT
        assert trial["scheduling"]["completed_attempts"] == SESSION_COUNT*TURNS
        assert trial["validity"]["status"] == validity.status
        assert tuple(trial["validity"]["reasons"]) == validity.reasons
        assert tuple(tuple(row) for row in trial["validity"]["observations"]) == validity.observations
        points = reader.metric_points(run.id, scope="trial", scope_id=trial["trial_id"], window="overall")
        assert record.checks[0].value == points["e2e"]["statistics"]["p99"]
    if scenario in {"pass", "slo_failure"}:
        assert all(record.validity[0].status == "pass" for record in evidence)
        assert all(record.status == ("pass" if scenario == "pass" else "fail") for record in evidence)
        assert any(record.phase == "confirm" for record in evidence)
        assert records[-1].lower == (25 if scenario == "pass" else None)
        assert records[-1].upper == (20 if scenario == "slo_failure" else None)
    else:
        assert len(trials) == 1
        assert records[-1].lower is None and records[-1].upper is None
        assert all(record.status == "indeterminate" for record in evidence)
        assert all(record.checks[0].status == ("pass" if scenario == "session_lag" else "fail") for record in evidence)
        validity = evidence[0].validity[0]
        observations = {key: value for key, value, unit in validity.observations}
        if scenario == "session_limited":
            assert "client_session_admission_pressure_outside_tolerance" in validity.reasons
            assert observations["session_load_ratio"] == pytest.approx(1, abs=0.2)
            assert observations["request_admitted_ratio"] == pytest.approx(1, abs=0.2)
        elif scenario == "session_lag":
            assert validity.reasons == ("session_scheduler_lag_ms_violated",)
            assert observations["session_scheduler_lag_max"] > 100
            assert observations["scheduler_lag_max"] < 100
            assert observations["session_load_ratio"] == pytest.approx(1, abs=0.2)
            assert observations["request_load_ratio"] == pytest.approx(1, abs=0.2)
        else:
            reason = ("request_pressure_outside_tolerance" if scenario == "supply_limited"
                      else "client_request_admission_pressure_outside_tolerance")
            assert reason in validity.reasons
            assert observations["session_admitted_ratio"] == pytest.approx(1, abs=0.2)
