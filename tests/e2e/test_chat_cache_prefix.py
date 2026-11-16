"""Verify Chat common-prefix preparation through the normal application entry point."""

import json

from aiohttp import web
import pytest

from benchmarks.cache_warmup_mock import StatefulCacheMock, config, write_rows
from perf_benchmark.app.main import execute_config
from perf_benchmark.app.preparation import PreparationFailed
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, archive
from perf_benchmark.plugins.saver.sqlite.parquet_reader import SummaryReader


SHARED_PREFIX_IDS = [4, 373, 371, 357, 370, 5, 290, 371, 360, 353, 370, 357]


def _chat_config(source, database, base_url, targets, *, policy, sessions, normalization):
    settings = config(source, database, base_url, targets, cache_warmup=policy, sessions=sessions)
    pipeline = settings["pipeline"]
    pipeline["normalization"] = normalization
    pipeline["executor"]["plugin"] = "openai-chat"
    pipeline["executor"]["settings"]["max_tokens"] = 3
    pipeline["scheduler"]["plugin"] = "session-closed-loop"
    pipeline["scheduler"]["settings"]["max_active_sessions"] = 1
    return settings


@pytest.mark.parametrize("live", [True, False], ids=["live", "recorded"])
async def test_chat_warms_only_prefix_shared_by_selected_first_turns(
    tmp_path, private_sealing_root, tokenizer_path, live,
):
    source, database = tmp_path / "sharegpt.jsonl", tmp_path / "run.sqlite"
    questions = ["shared alpha", "shared beta", "shared gamma", "unique first", "unique outside sample"]
    write_rows(source, [
        {"id": str(index), "conversations": [
            {"from": "human", "value": question},
            {"from": "gpt", "value": f"recorded-{index}"},
            {"from": "human", "value": "shared follow-up"},
            {"from": "gpt", "value": "unused recorded answer"},
        ]}
        for index, question in enumerate(questions)
    ])
    original = source.read_bytes()
    mock = StatefulCacheMock()
    async with mock.listen() as (base_url, targets):
        settings = _chat_config(
            source, database, base_url, targets, sessions=len(questions),
            policy={"source": "token_prefix", "tokens": 12, "max_requests": 2, "sessions": 4},
            normalization={"plugin": "sharegpt", "settings": {
                "multi_turn": True, "live_continuation": live, "tokenizer_path": str(tokenizer_path),
            }},
        )
        run = await execute_config(settings, tmp_path)

    assert run.status == "succeeded", run.error
    assert source.read_bytes() == original
    service, fill, *formal = mock.requests
    first_turns = formal[::2]
    assert [turn.body["messages"] for turn in first_turns] == [
        [{"role": "user", "content": question}] for question in questions
    ]
    assert [turn.body for turn in first_turns[:4]] == mock.render_requests
    assert all(turn.protocol == "chat" for turn in [service, *formal])
    assert all(turn.body["max_tokens"] == 3 for turn in formal)
    salt = first_turns[0].body["cache_salt"]
    assert service.body["cache_salt"] != salt
    assert {turn.body["cache_salt"] for turn in formal} == {salt}
    assert fill.protocol == "completions"
    assert {key: fill.body[key] for key in (
        "prompt", "model", "cache_salt", "max_tokens", "stream", "add_special_tokens",
    )} == {
        "prompt": SHARED_PREFIX_IDS, "model": "mock", "cache_salt": salt,
        "max_tokens": 1, "stream": False, "add_special_tokens": False,
    }
    assert first_turns[0].local_hits == 12
    assert first_turns[3].local_hits < 12
    for index, (first, followup) in enumerate(zip(first_turns, formal[1::2], strict=True)):
        assert followup.body["messages"] == [
            *first.body["messages"],
            {"role": "assistant", "content": first.output if live else f"recorded-{index}"},
            {"role": "user", "content": "shared follow-up"},
        ]
    assert mock.scrapes == {"worker-a": [2, 12], "worker-b": [2, 12]}

    sqlite = SQLiteResultReader(database)
    assert len(tuple(sqlite.iter_turn_records(run.id))) == 10
    assert len(tuple(sqlite.iter_attempt_records(run.id))) == 10
    formal_input_tokens = sum(turn.input_tokens for turn in formal)
    formal_hit_tokens = sum(turn.local_hits for turn in formal)
    for reader in (sqlite, SummaryReader(archive.archive_path(database))):
        trial, = reader.trials(run.id)
        assert trial["turn_count"] == 10
        preparation = trial["metadata"]["preparation"]
        assert preparation["succeeded_requests"] == 1
        fact = preparation["cache_warmup"]
        assert fact["selected_sessions"] == 4
        assert fact["input_count"] == fact["planned_requests"] == fact["succeeded_requests"] == 1
        assert fact["input_evidence"] == "rendered_chat_token_prefix"
        assert fact["prefix_tokens"] == 12 and fact["backend_verification"] == "unverified"
        points = reader.metric_points(run.id, scope="trial", scope_id=trial["trial_id"], window="overall")
        assert points["total_completion_tokens"]["statistics"]["value"] == 30
        assert points["total_prompt_tokens"]["statistics"]["value"] == formal_input_tokens
        assert points["prefix_cache_query_tokens"]["statistics"]["value"] == formal_input_tokens
        assert points["prefix_cache_hit_tokens"]["statistics"]["value"] == formal_hit_tokens


async def test_chat_snapshot_render_preserves_tools_and_routes_only_prefix_fills(
    tmp_path, private_sealing_root, tokenizer_path,
):
    source, database = tmp_path / "snapshots.jsonl", tmp_path / "run.sqlite"
    tools = [{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}]
    first_messages = [{"role": "system", "content": "Use lookup where applicable"},
                      {"role": "user", "content": "Earlier question"},
                      {"role": "assistant", "content": "Earlier answer"}]
    rows = [{
        "id": f"{session}-{turn}", "token_name": session, "created": f"2026-09-0{turn}T00:00:00Z",
        "messages": [*first_messages, {"role": "user", "content": f"{session} question {turn}"}],
        "tools": tools, "tool_choice": "auto", "chat_template_kwargs": {"enable_thinking": False},
        "add_generation_prompt": True,
    } for session in ("east", "west") for turn in (2, 1)]
    write_rows(source, rows)
    mock = StatefulCacheMock(capacity=256)
    async with mock.listen() as (base_url, targets):
        settings = _chat_config(
            source, database, base_url, targets, sessions=2,
            policy={"source": "token_prefix", "tokens": 8, "max_requests": 1, "sessions": 2,
                    "destinations": mock.destinations},
            normalization={"plugin": "openai-messages", "settings": {
                "multi_turn": True, "tokenizer_path": str(tokenizer_path),
            }},
        )
        settings["pipeline"]["executor"]["settings"]["extra_body"] = {"temperature": 0.2}
        run = await execute_config(settings, tmp_path)

    assert run.status == "succeeded", run.error
    service, first_fill, second_fill, third_fill, *formal = mock.requests
    fills = (first_fill, second_fill, third_fill)
    assert {turn.destination for turn in fills} == {"worker-a/0", "worker-a/1", "worker-b/0"}
    assert {turn.destination for turn in [service, *formal]} == {"shared_endpoint"}
    assert all(turn.protocol == "completions" for turn in fills)
    assert all(turn.body["prompt"] == [2, 347, 379, 290, 358, 373, 366, 355] for turn in fills)
    assert {turn.body["cache_salt"] for turn in fills} == {formal[0].body["cache_salt"]}
    assert mock.render_requests == [formal[0].body, formal[2].body]
    for turn, index in zip(formal, (1, 0, 3, 2), strict=True):
        assert turn.protocol == "chat"
        for name in ("messages", "tools", "tool_choice", "chat_template_kwargs", "add_generation_prompt"):
            assert turn.body[name] == rows[index][name]
        assert turn.body["temperature"] == 0.2
    assert formal[0].local_hits == 8
    assert mock.scrapes == {"worker-a": [4, 8], "worker-b": [4, 8]}
    trial, = SQLiteResultReader(database).trials(run.id)
    assert trial["turn_count"] == 4
    fact = trial["metadata"]["preparation"]["cache_warmup"]
    assert fact["input_count"] == 1
    assert fact["planned_requests"] == fact["succeeded_requests"] == 3
    assert [destination["covered_inputs"] for destination in fact["destinations"]] == [1, 1, 1]


@pytest.mark.parametrize("invalid", ["different-prefixes", "short-render", "invalid-id", "features", "salt", "http"])
async def test_chat_prefix_preparation_rejects_unusable_render(
    tmp_path, private_sealing_root, tokenizer_path, monkeypatch, invalid,
):
    source, database = tmp_path / "snapshots.jsonl", tmp_path / "run.sqlite"
    write_rows(source, [{
        "id": label, "token_name": label, "created": 0,
        "messages": [{"role": "user", "content": question}],
    } for label, question in (
        ("alpha", "shared private prompt"),
        ("beta", "unique private prompt" if invalid == "different-prefixes" else "shared second prompt"),
    )])
    mock = StatefulCacheMock()
    render_chat = mock.render_chat

    async def invalid_render(request):
        response = await render_chat(request)
        if len(mock.render_requests) == 1:
            return response
        rendered = json.loads(response.body)
        if invalid == "short-render":
            rendered["token_ids"] = rendered["token_ids"][:4]
        elif invalid == "invalid-id":
            rendered["token_ids"][0] = True
        elif invalid == "features":
            rendered["features"] = {"mm_hashes": {"image": ["example"]}}
        elif invalid == "salt":
            rendered["cache_salt"] = "different-cache-domain"
        elif invalid == "http":
            return web.Response(status=400, text="unique secret from upstream renderer")
        return web.json_response(rendered)

    monkeypatch.setattr(mock, "render_chat", invalid_render)
    async with mock.listen() as (base_url, targets):
        settings = _chat_config(
            source, database, base_url, targets, sessions=2,
            policy={"source": "token_prefix", "tokens": 12, "max_requests": 1, "sessions": 2},
            normalization={"plugin": "openai-messages", "settings": {
                "multi_turn": True, "tokenizer_path": str(tokenizer_path),
            }},
        )
        with pytest.raises(PreparationFailed) as failure:
            await execute_config(settings, tmp_path)

    assert "unique secret from upstream renderer" not in str(failure.value)
    assert len(mock.render_requests) == 2
    assert len(mock.requests) <= 1 and all(turn.protocol == "chat" for turn in mock.requests)
    assert mock.scrapes == {"worker-a": [], "worker-b": []}
    sqlite = SQLiteResultReader(database)
    run_id, = sqlite.run_ids()
    assert not list(sqlite.iter_turn_records(run_id))
    assert not list(sqlite.iter_attempt_records(run_id))
    for reader in (sqlite, SummaryReader(archive.archive_path(database))):
        trial, = reader.trials(run_id)
        assert trial["status"] == "failed" and trial["turn_count"] == 0
        fact = trial["metadata"]["preparation"]["cache_warmup"]
        assert fact["status"] == "failed" and fact["succeeded_requests"] == 0
        assert "unique secret from upstream renderer" not in json.dumps(fact)
