import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from dataclasses import replace

from aiohttp import web
from aiohttp.test_utils import TestServer
import duckdb
import pytest

from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.pipeline.scheduling.sweep import resolve_rules
from perf_benchmark.plugins.executor.openai_chat import OpenAIChatExecutor, validate
from perf_benchmark.plugins.metrics.standard import StandardMetrics, parse_settings
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, archive
from perf_benchmark.plugins.saver.sqlite.parquet_reader import SummaryReader
from tests.e2e.test_normalization_plugins import _config


def test_aisbench_tokenizer_path_must_be_a_local_path():
    with pytest.raises(ValueError, match="aisbench_tokenizer_path"):
        validate({"base_url": "http://localhost", "model": "model", "aisbench_tokenizer_path": []})


def test_report_sources_follow_the_fields_that_contributed():
    from perf_benchmark.plugins.metrics.standard.aisbench import Profile
    from tests.metrics.test_groups import fact

    empty_prefill = replace(fact("first"), response_frame_ns=(100, 200), response_frame_usage={})
    invalid_output = replace(fact("second"), response_frame_ns=(150, 220),
                             response_frame_usage={"prompt_tokens": 7, "completion_tokens": "invalid"},
                             response_frame_retokenized={"completion_tokens": 99})
    with duckdb.connect() as db:
        profile = Profile(db)
        profile.consume([empty_prefill, invalid_output])
        trial = SimpleNamespace(trial_id="trial", load_profile=SimpleNamespace(max_concurrency=2))
        points, _, _ = profile.trial_report(trial)
    total = {(p.metric, p.statistic): p for p in points if p.window == "aisbench_total"}
    assert total["Total Generated Tokens", "value"].unavailable_reason == "invalid_output_usage"
    assert total["PrefillTokenThroughput", "Average"].source == "final_profiling_turns"


async def test_retry_retokenizes_joined_prediction_and_releases_private_text(tmp_path):
    from perf_benchmark.pipeline.context import ExecutorContext
    from perf_benchmark.runtime.cancellation import CancellationToken

    local = tmp_path / "tokenizer"
    local.symlink_to(Path(__file__).resolve().parents[2] / "examples/scenarios/fixtures/tokenizer")
    plugin = OpenAIChatExecutor(validate({"base_url": "http://localhost", "model": "mock",
                                         "aisbench_tokenizer_path": "tokenizer"}))
    plugin.bind_run_paths(tmp_path)
    trial = SimpleNamespace(id="t", request_parameters={})
    runtime = await plugin.create_runtime(trial, ExecutorContext(CancellationToken(), capture_response_frames=True))
    attempt_input = SimpleNamespace(session=SimpleNamespace(id="s"), turn=SimpleNamespace(id="q"), attempt=1)
    prepared = SimpleNamespace(input=attempt_input,
                               body=SimpleNamespace(segments=[b'{"messages":[{"role":"user","content":"x"}]}']))
    try:
        assert await runtime._retokenize_response(prepared, ("", "hel"), usage=None, status="failed") is None
        attempt_input.attempt = 2
        result = await runtime._retokenize_response(prepared, ("", "lo"), usage=None, status="succeeded")
        assert result == {"prompt_tokens": 5, "completion_tokens": 1}
        assert not runtime._pending_predictions
        assert await runtime._retokenize_response(prepared, ("", "cancelled"), usage=None, status="cancelled") is None
        assert not runtime._pending_predictions
        assert await runtime._retokenize_response(prepared, ("", "stray"), usage=None, status="failed") is None
        await runtime.close_session("s")
        assert not runtime._pending_predictions
        # Losing an earlier attempt's text invalidates output retokenization.
        # Input tokenization uses the complete request and remains independent.
        assert await runtime._retokenize_response(prepared, None, usage=None, status="failed") is None
        counts = await runtime._retokenize_response(prepared, ("", "tail"), usage={}, status="succeeded")
        assert counts == {"prompt_tokens": 5}
        assert not runtime._pending_predictions
        with patch.object(runtime.reference_tokenizer, "count", side_effect=AssertionError("unexpected retokenization")):
            await runtime._retokenize_response(prepared, ("", "failed"), usage={"prompt_tokens": 7, "completion_tokens": 8}, status="failed")
            assert await runtime._retokenize_response(prepared, ("", "later"), usage=None, status="succeeded") is None
    finally:
        await runtime.close()


def test_aisbench_frame_capture_requires_explicit_opt_in():
    ordinary = StandardMetrics(parse_settings({})).describe()
    assert "aisbench_total" not in ordinary.windows
    enabled = StandardMetrics(parse_settings({"aisbench": True})).describe()
    assert enabled.requires_response_frames and not ordinary.requires_response_frames
    # Reference display statistics are not live SLO inputs.
    with pytest.raises(ValueError, match="unsupported SLO window"):
        resolve_rules({"slo": {"window": "aisbench_total", "rules": [
            {"metric": "TTFT", "statistic": "P99", "op": "le", "value": "100ms"},
        ]}}, enabled)
    with pytest.raises(ValueError, match="aisbench"):
        parse_settings({"aisbench": "false"})


@pytest.mark.parametrize(("partial_usage", "tokenizer"), [(False, False), (True, False), (True, True)])
async def test_streaming_chat_persists_aisbench_and_standard_windows(tmp_path, partial_usage, tokenizer):
    source = tmp_path / "questions.jsonl"
    source.write_text("".join(json.dumps({"id": str(i), "question": str(i), "answer": "ok",
                                         "input_tokens": 7, "output_tokens": 8}) + "\n" for i in range(4)))
    database = tmp_path / "parity.sqlite"

    async def respond(request):
        assert (await request.json())["stream"]
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n')
        await asyncio.sleep(0.015)
        await response.write(b'data: {"choices":[{"delta":{"content":"first"}}],"usage":{"prompt_tokens":3,"completion_tokens":8}}\n\n')
        await response.write(b'data: {"choices":[{"delta":{"content":" last"},"finish_reason":"stop"}]}\n\n')
        usage = {"prompt_tokens": 7}
        if not partial_usage:
            usage["completion_tokens"] = 8
        await response.write(("data: " + json.dumps({"choices": [], "usage": usage}) + "\n\n").encode())
        await response.write(b'data: [DONE]\n\n')
        return response

    app = web.Application()
    app.router.add_post("/v1/chat/completions", respond)
    async with TestServer(app) as server:
        config = _config(source, "gsm8k", {}, str(server.make_url("/")).rstrip("/"), database)
        pipeline = config["pipeline"]
        pipeline["selector"] = {"plugin": "all", "settings": {}}
        pipeline["scheduler"]["settings"]["stop"] = {"session_count": 4}
        pipeline["metrics"]["settings"]["aisbench"] = True
        if tokenizer:
            pipeline["executor"]["settings"]["aisbench_tokenizer_path"] = str(
                Path(__file__).resolve().parents[2] / "examples/scenarios/fixtures/tokenizer")
        run = await Coordinator().execute(config, base_dir=tmp_path)

    assert run.status == "succeeded"
    reader = SQLiteResultReader(database)
    trial, = reader.trials(run.id)
    scope = {"scope": "trial", "scope_id": trial["trial_id"]}
    standard = reader.metric_points(run.id, **scope, window="overall")
    total = reader.metric_points(run.id, **scope, window="aisbench_total")
    stable = reader.metric_points(run.id, **scope, window="aisbench_stable")
    assert total["Success Requests"]["statistics"] == {"value": 4}
    assert standard["total_completion_tokens"]["statistics"]["value"] == 32
    if partial_usage:
        # The pinned tokenizer encodes the actual prediction "first last" as two tokens.
        assert total["Total Generated Tokens"]["statistics"] == {"value": 8 if tokenizer else None}
        if tokenizer:
            assert total["Total Generated Tokens"]["source"] == "aisbench_tokenizer"
        else:
            assert total["Total Generated Tokens"]["unavailable_reason"] == "output_tokens_unavailable"
        assert total["OutputTokens"]["statistics"]["N"] == 4
    else:
        assert total["Total Generated Tokens"]["statistics"] == {"value": 32}
    assert total["Max Concurrency"]["source"] == "trial_load_profile"
    assert stable["Success Requests"]["statistics"] == {"value": 3}
    assert total["TTFT"]["unit"] == "ms"
    # A single read can carry both role and content. Native display rounds to 0.1 ms.
    assert total["TTFT"]["statistics"]["Average"] <= standard["ttft"]["statistics"]["am"] * 1000 + 0.05
    assert total["ITL"]["statistics"]["N"] == 4
    assert "P75" in total["OutputTokenThroughput"]["statistics"]
    assert total["OutputTokenThroughput"]["statistic_metadata"]["N"]["unit"] == "count"
    sealed = SummaryReader(archive.archive_path(database))
    assert sealed.metric_points(run.id, **scope, window="aisbench_total") == total
    assert sealed.metric_points(run.id, **scope, window="aisbench_stable") == stable
