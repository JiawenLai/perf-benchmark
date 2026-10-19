"""System prompt injection stays on the wire, and verbatim bodies cannot drop it.

Aligned with AIPerf PR #1328 at 3fc7d4c542.
Not covered by PyPI aiperf==0.13.0.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from perf_benchmark.core.models import Session, Turn
from perf_benchmark.core.profiles import RequestProfile
from perf_benchmark.pipeline.contracts.executor import ExecutorTrial
from perf_benchmark.pipeline.coordinator import (
    _bind_executor_paths,
    _reject_verbatim_system_prompt,
)
from perf_benchmark.plugins.executor.openai_chat import OpenAIChatExecutor, validate
from perf_benchmark.plugins.executor.openai_chat.system_prompt import (
    SYSTEM_PROMPT_JOIN_SEP,
    apply_system_profile,
    merge_system_prompt,
    prepend_system_text,
    read_system_prompt_file,
)
from perf_benchmark.runtime.http.rust_executor import RustHttpExecutorRuntime


def _plugin(settings):
    base = {"base_url": "http://127.0.0.1:1", "model": "test"}
    return OpenAIChatExecutor(validate({**base, **settings}))


def _runtime(plugin, ctx):
    return RustHttpExecutorRuntime(
        plugin,
        plugin.settings_for_trial(ExecutorTrial("trial")),
        ctx.cancellation,
        "openai-chat",
    )


def _message_turn(ctx, identifier, message, *, context_mode="recorded", recorded=None):
    ref = ctx.payloads.append(json.dumps(message, separators=(",", ":")).encode())
    recorded_ref = None
    if recorded is not None:
        recorded_ref = ctx.payloads.append(json.dumps(recorded, separators=(",", ":")).encode())
    return Turn(
        id=identifier,
        request_payload_ref=ref,
        recorded_response_payload_ref=recorded_ref,
        reference_output_tokens=3,
        requested_output_tokens=3,
        context_mode=context_mode,
        profile=RequestProfile(
            message_count=1,
            text_chars=len(message["content"]) if isinstance(message.get("content"), str) else 0,
            system_chars=(
                len(message["content"])
                if message.get("role") == "system" and isinstance(message.get("content"), str)
                else 0
            ),
            system_tokens_estimate=0,
        ),
    )


async def _body(runtime, session, turn, ctx):
    from perf_benchmark.pipeline.contracts.executor import AttemptInput

    prepared = await runtime.prepare_attempt(
        AttemptInput.capture(session, turn, {}, attempt=1, payloads=ctx.payloads)
    )
    raw = b"".join(bytes(part) for part in prepared.body.segments)
    return json.loads(raw), raw, prepared


def test_settings_reject_empty_or_duplicate_system_prompt():
    with pytest.raises(ValueError, match="mutually exclusive"):
        validate(
            {
                "base_url": "http://127.0.0.1:1",
                "model": "test",
                "system_prompt": "POLICY",
                "system_prompt_file": "policy.txt",
            }
        )
    with pytest.raises(ValueError, match="non-empty text"):
        validate({"base_url": "http://127.0.0.1:1", "model": "test", "system_prompt": "  "})
    with pytest.raises(ValueError, match="non-empty path"):
        validate({"base_url": "http://127.0.0.1:1", "model": "test", "system_prompt_file": ""})


def test_system_prompt_file_is_read_once_at_bind(tmp_path: Path):
    prompt = tmp_path / "policy.txt"
    prompt.write_text("POLICY\n", encoding="utf-8")
    plugin = _plugin({"system_prompt_file": "policy.txt"})
    plugin.bind_run_paths(tmp_path)
    assert plugin.resolved_system_prompt() == "POLICY\n"
    prompt.write_text("CHANGED", encoding="utf-8")
    assert plugin.resolved_system_prompt() == "POLICY\n"
    missing = _plugin({"system_prompt_file": "missing.txt"})
    with pytest.raises(ValueError, match="does not exist"):
        missing.bind_run_paths(tmp_path)
    empty = tmp_path / "empty.txt"
    empty.write_text("\n", encoding="utf-8")
    with pytest.raises(ValueError, match="empty"):
        read_system_prompt_file(empty)


def test_unbound_relative_prompt_uses_cwd(tmp_path, monkeypatch):
    (tmp_path / "policy.txt").write_text("CWD", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    plugin = _plugin({"system_prompt_file": "policy.txt"})
    assert plugin.resolved_system_prompt() == "CWD"


def test_unreadable_system_prompt_file(tmp_path, monkeypatch):
    path = tmp_path / "policy.txt"
    path.write_text("POLICY", encoding="utf-8")

    def fail(self, encoding="utf-8"):
        raise OSError("denied")

    monkeypatch.setattr(Path, "read_text", fail)
    with pytest.raises(ValueError, match="unreadable"):
        read_system_prompt_file(path)


def test_load_gate_rejects_any_verbatim_turn(tmp_path):
    plugin = _plugin({"system_prompt": "POLICY"})
    with pytest.raises(ValueError, match="context_mode=snapshot"):
        plugin.validate_loaded_turns(["recorded", "snapshot"])
    plugin.validate_loaded_turns(["recorded", "live"])
    plugin.validate_loaded_turns([])
    plain = _plugin({})
    plain.validate_loaded_turns(["snapshot"])

    ctx = SimpleNamespace(
        binding=lambda stage: SimpleNamespace(plugin=plugin),
        base_dir=tmp_path,
    )
    corpus = SimpleNamespace(
        plans=[
            SimpleNamespace(turns=[SimpleNamespace(context_mode="recorded")]),
            SimpleNamespace(turns=[SimpleNamespace(context_mode="snapshot")]),
        ]
    )
    with pytest.raises(ValueError, match="structured turns") as raised:
        _reject_verbatim_system_prompt(ctx, corpus)
    message = str(raised.value)
    assert "trace body" in message
    assert "Any such turn" in message
    _reject_verbatim_system_prompt(
        SimpleNamespace(binding=lambda stage: SimpleNamespace(plugin=object()), base_dir=tmp_path),
        corpus,
    )
    seen = {}

    def bind(base_dir):
        seen["base"] = base_dir

    _bind_executor_paths(
        SimpleNamespace(
            binding=lambda stage: SimpleNamespace(plugin=SimpleNamespace(bind_run_paths=bind)),
            base_dir=tmp_path,
        )
    )
    assert seen["base"] == tmp_path


async def test_snapshot_system_prompt_is_rejected_before_send(trial_context):
    ctx = trial_context("executor")
    turn = _message_turn(
        ctx,
        "turn",
        {"role": "user", "content": "hi"},
        context_mode="snapshot",
    )
    ctx.payloads.seal()
    plugin = _plugin({"system_prompt": "POLICY"})
    runtime = _runtime(plugin, ctx)
    try:
        with pytest.raises(ValueError, match="verbatim request bodies"):
            await _body(runtime, Session(turns=[turn], id="session"), turn, ctx)
    finally:
        await runtime.close()
        ctx.payloads.close()


@pytest.mark.parametrize("context_mode", ["recorded", "live"])
async def test_structured_body_contains_system_prompt(trial_context, context_mode):
    ctx = trial_context("executor")
    turn = _message_turn(ctx, "turn", {"role": "user", "content": "hi"}, context_mode=context_mode)
    ctx.payloads.seal()
    plugin = _plugin({"system_prompt": "POLICY"})
    runtime = _runtime(plugin, ctx)
    try:
        body, raw, prepared = await _body(runtime, Session(turns=[turn], id="session"), turn, ctx)
        assert body["messages"] == [
            {"role": "system", "content": "POLICY"},
            {"role": "user", "content": "hi"},
        ]
        assert b"POLICY" in raw
        assert "instructions" not in body
        profile = prepared.request_facts.profile
        assert profile.system_chars == len("POLICY")
        assert profile.text_chars == len("POLICY") + len("hi")
        assert profile.message_count == 2
        assert profile.system_tokens_estimate is None
        again, _, _ = await _body(runtime, Session(turns=[turn], id="session"), turn, ctx)
        assert again == body
        with ctx.payloads.view(turn.request_payload_ref) as stored:
            assert json.loads(bytes(stored)) == {"role": "user", "content": "hi"}
    finally:
        await runtime.close()
        ctx.payloads.close()


async def test_system_prompt_file_is_on_the_wire(trial_context, tmp_path):
    prompt = tmp_path / "policy.txt"
    prompt.write_text("FROM-FILE", encoding="utf-8")
    ctx = trial_context("executor")
    turn = _message_turn(ctx, "turn", {"role": "user", "content": "hi"})
    ctx.payloads.seal()
    plugin = _plugin({"system_prompt_file": str(prompt)})
    plugin.bind_run_paths(tmp_path)
    runtime = _runtime(plugin, ctx)
    try:
        body, raw, _ = await _body(runtime, Session(turns=[turn], id="session"), turn, ctx)
        assert body["messages"][0] == {"role": "system", "content": "FROM-FILE"}
        assert b"FROM-FILE" in raw
    finally:
        await runtime.close()
        ctx.payloads.close()


@pytest.mark.parametrize("content", ["SYS-A", [{"type": "text", "text": "SYS-A"}]])
async def test_authored_system_merges_into_one_carrier(trial_context, content):
    ctx = trial_context("executor")
    system = _message_turn(
        ctx,
        "system",
        {"role": "system", "content": content},
        recorded={"role": "assistant", "content": "ack"},
    )
    user = _message_turn(ctx, "user", {"role": "user", "content": "hi"})
    ctx.payloads.seal()
    plugin = _plugin({"system_prompt": "POLICY"})
    runtime = _runtime(plugin, ctx)
    try:
        body, raw, _ = await _body(
            runtime,
            Session(turns=[system, user], id="session"),
            user,
            ctx,
        )
        carriers = [message for message in body["messages"] if message["role"] == "system"]
        assert len(carriers) == 1
        assert "instructions" not in body
        assert body["messages"][-1] == {"role": "user", "content": "hi"}
        merged = carriers[0]["content"]
        if isinstance(content, str):
            assert merged == f"POLICY{SYSTEM_PROMPT_JOIN_SEP}{content}"
            flattened = merged
        else:
            assert merged[0] == {"type": "text", "text": "POLICY" + SYSTEM_PROMPT_JOIN_SEP}
            assert merged[1:] == content
            flattened = "".join(part["text"] for part in merged)
        assert flattened == f"POLICY{SYSTEM_PROMPT_JOIN_SEP}SYS-A"
        assert raw.count(b"POLICY") == 1
        with ctx.payloads.view(system.request_payload_ref) as stored:
            assert json.loads(bytes(stored))["content"] == content
        again, _, _ = await _body(
            runtime,
            Session(turns=[system, user], id="session"),
            user,
            ctx,
        )
        assert again["messages"][0] == body["messages"][0]
    finally:
        await runtime.close()
        ctx.payloads.close()


def test_merge_shapes_do_not_duplicate_or_mutate():
    prompt = "POLICY"
    string_message = json.dumps(
        {"role": "system", "content": "SYS-A"},
        separators=(",", ":"),
    ).encode()
    list_message = json.dumps(
        {"role": "system", "content": [{"type": "text", "text": "SYS-A"}]},
        separators=(",", ":"),
    ).encode()
    string_merge = merge_system_prompt((string_message,), prompt)
    list_merge = merge_system_prompt((list_message,), prompt)
    string_content = json.loads(string_merge.messages[0])["content"]
    list_content = json.loads(list_merge.messages[0])["content"]
    assert string_content == f"{prompt}{SYSTEM_PROMPT_JOIN_SEP}SYS-A"
    assert "".join(part["text"] for part in list_content) == string_content
    assert prepend_system_text(prompt, {"type": "text", "text": "SYS-A"})[1] == {
        "type": "text",
        "text": "SYS-A",
    }
    assert prepend_system_text(prompt, "") == prompt
    assert prepend_system_text(prompt, None) == prompt
    unchanged = RequestProfile()
    assert apply_system_profile(unchanged, None) is unchanged
    adjusted = apply_system_profile(unchanged, string_merge)
    assert adjusted.message_count is None
    assert adjusted.system_chars is None
    assert adjusted.system_tokens_estimate is None


def test_unsupported_system_content_is_replaced(caplog):
    message = json.dumps({"role": "system", "content": 1}, separators=(",", ":")).encode()
    with caplog.at_level("WARNING"):
        merged = merge_system_prompt((message,), "POLICY")
    assert json.loads(merged.messages[0]) == {"role": "system", "content": "POLICY"}
    assert "unsupported type" in caplog.text
    with pytest.raises(ValueError, match="JSON object"):
        merge_system_prompt((b"[]",), "POLICY")
    with pytest.raises(ValueError, match="no messages"):
        merge_system_prompt((), "POLICY")
