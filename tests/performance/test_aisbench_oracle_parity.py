"""Compare persisted product metrics with independently generated native JSON/CSV tables."""

import asyncio
import json
from dataclasses import replace
from itertools import groupby
from pathlib import Path
from types import SimpleNamespace

import pytest

from benchmarks.cross_tool_runners.aisbench_tables import compare_tables, read_aisbench_profile
from perf_benchmark.core.models import (
    LifecycleMeasurements, RequestMeasurements, Run, Session, Trial, Turn, TurnMeasurements,
)
from perf_benchmark.pipeline.contracts.executor import AttemptResult, ExecutorTrial
from perf_benchmark.pipeline.contracts.facts import (
    LoadProfile, RepetitionPlan, ResourceLimits, TrialFact, TrialSchedulingFact,
)
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.results.measurement import ResponseTrace
from perf_benchmark.pipeline.results.metrics import MetricsRuntime
from perf_benchmark.pipeline.results.saver import SaverRuntime
from perf_benchmark.plugins.metrics.standard import StandardMetrics, parse_settings
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, SQLiteSaver


FIXTURES = Path(__file__).parent / "fixtures/aisbench_parity"
CASES = json.loads((FIXTURES / "cases.json").read_text())
ORACLE = json.loads((FIXTURES / "expected.json").read_text())


def frozen_response(row):
    first = row["start_ns"]
    last = row["events"][-1]["time_ns"]
    contents = [e["time_ns"] for e in row["events"] if e["kind"] == "content"]
    frames = tuple(e["time_ns"] for e in row["events"] if e["kind"] in {"role", "content", "usage", "response"}
                   and not e.get("sse_prefix"))
    usage, frame_usage = {}, None
    for event in row["events"]:
        if fields := event.get("usage"):
            usage.update({k: v for k, v in fields.items() if type(v) is int and v >= 0})
            if not event.get("sse_prefix"):
                frame_usage = {k: fields[k] for k in ("prompt_tokens", "completion_tokens") if k in fields}
    trace = ResponseTrace(
        row["turn_id"], tuple((t, 1, 1) for t in contents), row["attempt_no"],
        response_frame_ns=frames, response_frame_usage=frame_usage,
    )
    request = RequestMeasurements(
        attempts=row["attempt_no"], response_mode="stream" if row["stream"] else "non_stream",
        started_ns=first, first_output_ns=next(iter(contents), None),
        last_output_ns=contents[-1] if contents else None, response_completed_ns=last,
        http_status=503 if row["events"][0]["kind"] == "http_error" else 200,
        output_event_count=len(contents), output_chars=len(contents),
    )
    return AttemptResult(
        row["turn_id"], row["attempt_no"], status="succeeded" if row["success"] else "failed",
        request=request, usage=usage, trace=trace, error=None if row["success"] else "fixture failure",
    )


async def store_fixture(case, path, stage_context, *, tokenizer_path=None):
    run = Run(id="run", name="AISBench parity")
    trial = Trial(id="trial", run_id=run.id, status="succeeded")
    plugin = StandardMetrics(parse_settings({"aisbench": True}))
    chat = None
    if tokenizer_path is not None:
        from perf_benchmark.plugins.executor.openai_chat import OpenAIChatExecutor, validate

        chat_plugin = OpenAIChatExecutor(validate({
            "model": "oracle", "base_url": "http://localhost", "aisbench_tokenizer_path": str(tokenizer_path),
        }))
        ctx = replace(stage_context("executor", run=run), capture_response_frames=True)
        chat = await chat_plugin.create_runtime(ExecutorTrial(trial.id), ctx)
    sink = await SaverRuntime.create(SQLiteSaver({"path": str(path)}), run, stage_context("saver", run=run))
    try:
        runtime = await MetricsRuntime.create(plugin, stage_context("metrics", run=run),
                                              publish_results=sink.write_results, wait_for_results=sink.wait_for_headroom)
        try:
            await sink.write_trial(trial)
            collector = await runtime.open_trial(trial)
            try:
                for ordinal, (turn_id, group) in enumerate(groupby(case["requests"], key=lambda r: r["turn_id"])):
                    rows = list(group)
                    session = Session(id=f"s-{turn_id}", trial_id=trial.id, ordinal=ordinal, turns=[])
                    await sink.write_session(session)
                    turn = Turn(id=turn_id, session_id=session.id, request_payload_ref=PayloadRef(0, 1))
                    for row in rows:
                        attempt = frozen_response(row)
                        if chat is not None:
                            data = [e for e in row["events"] if e["kind"] in {"content", "response"} and not e.get("sse_prefix")]
                            prediction = ("".join(e.get("reasoning", "") for e in data),
                                          "".join(e.get("text", "x") for e in data))
                            # Replay frozen decode results through the same runtime that
                            # merges failed/successful attempts before tokenizing.
                            prepared = SimpleNamespace(input=SimpleNamespace(turn=turn, session=session),
                                                       body=SimpleNamespace(segments=(b'{"messages":[{"role":"user","content":"x"}]}',)))
                            counted = await chat._retokenize_response(prepared, prediction, usage=attempt.trace.response_frame_usage,
                                                                     status=attempt.status)
                            attempt.trace = replace(attempt.trace, response_frame_retokenized=counted)
                        turn.status = attempt.status
                        turn.error = attempt.error
                        turn.usage = attempt.usage
                        turn.measurements = TurnMeasurements(
                            lifecycle=LifecycleMeasurements(rows[0]["start_ns"], attempt.request.response_completed_ns),
                            request=attempt.request,
                        )
                        collector.record_attempt(turn, attempt)
                    collector.record_turn(turn, attempt.trace)
                    if turn.status == "failed":
                        trial.status = "failed"
                cap = case["max_concurrency"]
                fact = TrialFact(
                    trial.id, trial.status, LoadProfile("fixed", max_concurrency=cap), ResourceLimits(cap, cap, cap),
                    None, RepetitionPlan(), TrialSchedulingFact(),
                )
                report = await collector.finalize(trial, fact)
            finally:
                await collector.close()
            await sink.write_metric_points(report.points)
            await sink.write_trial(trial, fact)
            await sink.flush()
        finally:
            await runtime.close()
    finally:
        await sink.close()
        if chat is not None:
            await chat.close()


FALLBACK = {"repeated_partial_usage", "stream_no_usage", "non_stream_no_usage", "retry_retokenized_prediction"}


def compare_without_tokenizer(name, native, reader):
    # The upstream loader retokenizes a raw zero after recursive_update replaces
    # it with None. Keep every native value, check each product gap and compare
    # the remaining published cells (including every independently knowable N).
    with pytest.raises(ValueError, match="tokens_unavailable"):
        read_aisbench_profile(reader, "run", "trial")
    gaps = {}
    actual = read_aisbench_profile(reader, "run", "trial", tokenizer_gaps=gaps)
    wanted, observable = {}, {}
    stats = ("Average", "Min", "Max", "Median", "P75", "P90", "P99")
    for stage, table in native.items():
        if table is None:
            observable[stage] = None
            continue
        missing_input = name != "retry_retokenized_prediction"
        fields = {"Total Generated Tokens": "output", "Output Token Throughput": "output",
                  "Total Token Throughput": "input" if missing_input else "output"}
        dependencies = {"OutputTokens": "output", "OutputTokenThroughput": "output"}
        if missing_input:
            fields.update({"Total Input Tokens": "input", "Input Token Throughput": "input"})
            dependencies["InputTokens"] = "input"
            if name != "non_stream_no_usage":
                dependencies["PrefillTokenThroughput"] = "input"
        if name != "non_stream_no_usage":
            dependencies["TPOT"] = "output"
        for metric, reason in fields.items():
            wanted[(stage, metric, "value")] = f"{reason}_tokens_unavailable"
        for metric, reason in dependencies.items():
            missing = (*stats, "N") if name in {"stream_no_usage", "retry_retokenized_prediction"} and metric == "TPOT" else stats
            for stat in missing:
                wanted[(stage, metric, stat)] = f"{reason}_tokens_unavailable"
        request = {}
        for metric, values in table["request"].items():
            known = {k: v for k, v in values.items() if (stage, metric, k) not in wanted}
            if known:
                request[metric] = known
        observable[stage] = {
            "common": {k: v for k, v in table["common"].items() if (stage, k, "value") not in wanted},
            "request": request,
        }
    assert gaps == wanted
    compare_tables(observable, actual)
    return actual


@pytest.mark.parametrize("name", CASES)
async def test_frozen_facts_match_every_native_displayed_field(name, tmp_path, stage_context):
    assert ORACLE["revision"] == "5205238fbaaff7dfb1894c5f7745cc1eae00529b"
    assert CASES.keys() == ORACLE["cases"].keys()
    path = tmp_path / "metrics.sqlite"
    await store_fixture(CASES[name], path, stage_context)

    def compare_reader():
        native = ORACLE["cases"][name]
        reader = SQLiteResultReader(path)
        windows = {w["window"]: w for w in reader.metric_windows("run", scope="trial", scope_id="trial")}
        for stage, code in ORACLE["native_errors"].get(name, {}).items():
            reason = {"CALC-DATA-002": "stable_stage_not_found", "SUMM-MTRC-001": "all_requests_failed"}[code]
            assert windows[f"aisbench_{stage}"]["unavailable_reason"] == reason
        if name in FALLBACK:
            actual = compare_without_tokenizer(name, native, reader)
        else:
            actual = read_aisbench_profile(reader, "run", "trial")
            compare_tables(native, actual)
        if name in {"zero_width", "zero_width_no_success"}:
            # SQLite requires a finite REAL. Distinguish the native IEEE values
            # and the three absent token-rate cells before comparing the whole table.
            token, reason = (("inf req/s", "aisbench_positive_infinity") if name == "zero_width"
                             else ("nan req/s", "aisbench_nan"))
            rates = reader.metric_points("run", scope="trial", scope_id="trial", window="aisbench_stable")
            assert native["stable"]["common"]["Request Throughput"] == token
            assert rates["Request Throughput"]["statistics"]["value"] is None
            assert rates["Request Throughput"]["statistic_metadata"]["value"]["unavailable_reason"] == reason
            for metric in ("Input Token Throughput", "Output Token Throughput", "Total Token Throughput"):
                assert metric not in native["stable"]["common"]
                assert rates[metric]["statistics"]["value"] is None
                assert rates[metric]["statistic_metadata"]["value"]["unavailable_reason"] == "zero_duration"
        if name == "mixed_failure_retry":
            assert len(list(reader.iter_attempt_records("run"))) == 6
            assert len(list(reader.iter_turn_records("run"))) == 5
        if name == "repeated_partial_usage":
            turns = {t["turn_id"]: t for t in reader.iter_turn_records("run")}
            assert turns["prompt-last"]["usage"] == {"prompt_tokens": 7, "completion_tokens": 2}
            raw = ORACLE["request_outputs"][name]["prompt-last"]
            assert (raw["input_tokens"], raw["output_tokens"]) == (7, 0)
            assert native["total"]["common"]["Total Generated Tokens"] == 6
        if name in {"stream_no_usage", "non_stream_no_usage"}:
            raw = ORACLE["request_outputs"][name]["missing"]
            assert (raw["input_tokens"], raw["output_tokens"]) == (0, 0)
            assert (native["total"]["common"]["Total Input Tokens"],
                    native["total"]["common"]["Total Generated Tokens"]) == (5, 1)
        if name == "retry_retains_usage":
            final, = reader.iter_turn_records("run")
            assert final["usage"] == {}
            assert actual["total"]["common"]["Total Generated Tokens"] == 4

    await asyncio.to_thread(compare_reader)


async def test_incomplete_product_usage_fails_native_comparison(tmp_path, stage_context):
    case = CASES["singleton"]
    row, = case["requests"]
    path = tmp_path / "incomplete.sqlite"
    # A present JSON null asks the native summarizer to retokenize the original
    # text. An offline usage-only comparison cannot substantiate that replacement.
    events = [{**e, "usage": {**e["usage"], "prompt_tokens": None}} if e.get("usage") else e
              for e in row["events"]]
    await store_fixture({**case, "requests": [{**row, "input_tokens": None, "events": events}]}, path, stage_context)

    def check_coverage():
        reader = SQLiteResultReader(path)
        rows = reader.metric_points("run", scope="trial", scope_id="trial", window="aisbench_total")
        meta = rows["InputTokens"]["statistic_metadata"]["Average"]
        assert rows["InputTokens"]["statistics"]["Average"] is None
        assert meta["availability"] == "unavailable" and meta["unavailable_reason"] == "input_tokens_unavailable"
        assert rows["TTFT"]["statistics"]["Average"] == 10.0
        with pytest.raises(ValueError, match="(?i)usage|token"):
            read_aisbench_profile(reader, "run", "trial")

    await asyncio.to_thread(check_coverage)


async def test_missing_unavailable_metadata_or_wrong_version_fails_acceptance(tmp_path, stage_context):
    path = tmp_path / "singleton.sqlite"
    await store_fixture(CASES["singleton"], path, stage_context)

    def check_reader():
        reader = SQLiteResultReader(path)

        class ChangedView:
            metric_windows = reader.metric_windows

            def __init__(self, change):
                self.change = change

            def metric_points(self, *args, **kwargs):
                records = reader.metric_points(*args, **kwargs)
                if kwargs["window"] == "aisbench_total":
                    self.change(records)
                return records

        def remove_n(records):
            del records["TPOT"]["statistics"]["N"]
            del records["TPOT"]["statistic_metadata"]["N"]

        for change, field in (
            (lambda records: records.pop("TPOT"), "TPOT"),
            (remove_n, "N"),
            (lambda records: records["TTFT"].update(formula_version="different"), "version"),
        ):
            with pytest.raises(ValueError, match=field):
                read_aisbench_profile(ChangedView(change), "run", "trial")

    await asyncio.to_thread(check_reader)


@pytest.mark.parametrize("name", sorted(FALLBACK))
async def test_identical_local_tokenizer_restores_all_upstream_cells(name, tmp_path, stage_context):
    from perf_benchmark.plugins.executor.openai_chat.reference_tokens import ReferenceTokenizer

    tokenizer_path = Path(__file__).resolve().parents[2] / "examples/scenarios/fixtures/tokenizer"
    path = tmp_path / "retokenized.sqlite"
    await store_fixture(CASES[name], path, stage_context, tokenizer_path=tokenizer_path)
    if name == "retry_retokenized_prediction":
        # Summing separately or retaining only the last attempt gives a different count.
        tok = ReferenceTokenizer(tokenizer_path)
        def count(reasoning, content):
            return tok.count((), (reasoning, content), need_input=False, need_output=True)["completion_tokens"]

        first = count("first ", "a b")
        last = count("second", "c")
        combined = count("first second", "a bc")
        native = ORACLE["cases"][name]["total"]["common"]["Total Generated Tokens"]
        assert native == combined and native != first + last and native != last

    def compare_reader():
        actual = read_aisbench_profile(SQLiteResultReader(path), "run", "trial")
        compare_tables(ORACLE["cases"][name], actual)

    await asyncio.to_thread(compare_reader)
