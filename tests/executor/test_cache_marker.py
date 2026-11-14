"""Cache markers preserve source bodies and share one identity per graph play."""

from copy import deepcopy
from dataclasses import dataclass
import json
import re

import pytest

from perf_benchmark.core.models import Session, Turn
from perf_benchmark.core.profiles import Continuation, RequestProfile
from perf_benchmark.pipeline.contracts.executor import AttemptInput, AttemptPlan, ExecutorTrial
from perf_benchmark.pipeline.preparation.payloads import BlobStore
from perf_benchmark.plugins.executor import (
    openai_chat,
    openai_completions,
    openai_embeddings,
    openai_responses,
    rerank,
)


SOURCE = 'first user: 你好, "quoted", \\slash\nand a newline'
PRIVATE_TEXT = "BODY_CONTENT_SHOULD_NOT_ESCAPE"
MODULES = {
    "chat": (openai_chat, openai_chat.OpenAIChatExecutor),
    "completion": (openai_completions, openai_completions.OpenAICompletionsExecutor),
    "responses": (openai_responses, openai_responses.ResponsesExecutor),
}


@pytest.mark.parametrize("kind,payload", [
    ("chat", {"messages": PRIVATE_TEXT}),
    ("chat", {"messages": [{"role": "user", "content": [PRIVATE_TEXT]}]}),
    ("responses", {"input": [PRIVATE_TEXT]}),
    ("responses", {"input": [{"role": "user", "content": [PRIVATE_TEXT]}]}),
    ("completion", {"prompt": [PRIVATE_TEXT]}),
])
async def test_malformed_prefix_errors_do_not_include_body_content(payloads, kind, payload):
    turn = _turn(payloads, payload, kind=kind)
    payloads.seal()
    with pytest.raises(ValueError) as failure:
        await _prepare(_plugin(kind), payloads, _session([turn]))
    assert PRIVATE_TEXT not in str(failure.value)
    assert PRIVATE_TEXT not in repr(failure.value)
    payloads.close()


SNAPSHOTS = (
    pytest.param("completion", {"prompt": SOURCE}, ("prompt",), id="completion"),
    pytest.param(
        "chat",
        {"messages": [
            {"role": "system", "content": "system stays"},
            {"role": "user", "content": SOURCE},
            {"role": "assistant", "content": "recorded answer"},
            {"role": "user", "content": "later user stays"},
        ]},
        ("messages", 1, "content"),
        id="chat-history",
    ),
    pytest.param(
        "chat",
        {"messages": [
            {"role": "system", "content": "system stays"},
            {"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,eA=="}},
                {"type": "text", "text": SOURCE},
                {"type": "text", "text": "later text stays"},
            ]},
        ]},
        ("messages", 1, "content", 1, "text"),
        id="chat-multimodal",
    ),
    pytest.param("responses", {"input": SOURCE}, ("input",), id="responses-string"),
    pytest.param(
        "responses",
        {"input": [
            {"role": "system", "content": "system stays"},
            {"type": "message", "role": "user", "content": [
                {"type": "input_image", "image_url": "data:image/png;base64,eA=="},
                {"type": "input_text", "text": SOURCE},
                {"type": "input_text", "text": "later text stays"},
            ]},
            {"role": "user", "content": "later user stays"},
        ]},
        ("input", 1, "content", 1, "text"),
        id="responses-multimodal",
    ),
)


@pytest.fixture
def payloads():
    store = BlobStore()
    try:
        yield store
    finally:
        store.close()


def _encode(payload):
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()


def _plugin(kind, isolation="first_turn_prefix"):
    module, factory = MODULES[kind]
    settings = {
        "base_url": "http://127.0.0.1:1",
        "model": "model",
        "cache_isolation": isolation,
    }
    if kind == "chat":
        settings["max_tokens"] = 2
    return factory(module.validate(settings))


def _turn(payloads, payload, *, kind="chat", turn_id="turn", mode="snapshot", chars=100):
    return Turn(
        payloads.append(_encode(payload)),
        id=turn_id,
        input_kind=kind,
        context_mode=mode,
        estimated_input_tokens=37,
        reference_output_tokens=41,
        requested_output_tokens=2,
        profile=RequestProfile(
            input_items=1,
            message_count=1,
            text_chars=chars,
            system_chars=0,
            developer_chars=0,
        ),
    )


def _session(turns, *, session_id="session", graph_id="graph", warmup=False, cycle=0):
    session = Session(
        id=session_id,
        turns=turns,
        metadata={"replay_graph_id": graph_id, "warmup": warmup, "cycle": cycle},
    )
    session.link()
    return session


@dataclass(frozen=True)
class _Request:
    payload: dict
    encoded: bytes
    profile: RequestProfile


async def _prepare(plugin, payloads, session, *, turn=None, trial_id="trial", history=None, attempt=1,
                   cache_domain="formal"):
    current = session.turns[-1] if turn is None else turn
    value = AttemptInput.capture(
        session, current, {} if history is None else history, attempt=attempt, payloads=payloads,
        cache_domain=cache_domain,
    )
    settings = plugin.settings_for_trial(ExecutorTrial(trial_id))
    spec = plugin.build_request(value, settings)
    body = await spec.build_body(spec)
    try:
        assert any(isinstance(segment, memoryview) for segment in body.segments)
        encoded = b"".join(body.segments)
        assert body.content_length == len(encoded)
        assert spec.request_facts.profile.body_bytes == len(encoded)
        return _Request(json.loads(encoded), encoded, spec.request_facts.profile)
    finally:
        body.release()


def _at(payload, path):
    for item in path:
        payload = payload[item]
    return payload


def _prefix(sent, original=SOURCE):
    assert sent.endswith(original)
    prefix = sent[:-len(original)]
    assert re.fullmatch(r"\[rid:[0-9a-f]{12}\]\n\n", prefix)
    return prefix


@pytest.mark.parametrize("kind,payload,path", SNAPSHOTS)
async def test_snapshot_marker_changes_only_first_user_text_and_wire_profile(payloads, kind, payload, path):
    turn = _turn(payloads, payload, kind=kind)
    session = _session([turn])
    payloads.seal()
    baseline = await _prepare(_plugin(kind, "none"), payloads, session)
    sent = await _prepare(_plugin(kind), payloads, session)
    prefix = _prefix(_at(sent.payload, path))
    expected = deepcopy(baseline.payload)
    _at(expected, path[:-1])[path[-1]] = prefix + SOURCE
    assert sent.payload == expected
    assert sent.encoded.count(_encode(prefix)[1:-1]) == 1
    assert sent.profile.cache_isolation == "first_turn_prefix_sent"
    assert sent.profile.text_chars == baseline.profile.text_chars + len(prefix)
    assert sent.profile.body_bytes == baseline.profile.body_bytes + len(_encode(prefix)[1:-1])
    assert sent.profile.system_chars == baseline.profile.system_chars
    assert sent.profile.developer_chars == baseline.profile.developer_chars
    assert turn.profile.text_chars == 100
    assert turn.estimated_input_tokens == 37
    assert turn.reference_output_tokens == 41
    assert turn.requested_output_tokens == 2
    with payloads.view(turn.request_payload_ref) as original:
        assert bytes(original) == _encode(payload)


@pytest.mark.parametrize("mode", ["live", "recorded"])
async def test_chat_history_injects_one_marker_into_the_original_first_user(payloads, mode):
    first_payload = {"role": "user", "content": SOURCE}
    second_payload = {"role": "user", "content": "follow up stays"}
    answer = {"role": "assistant", "content": "answer stays"}
    first = _turn(payloads, first_payload, turn_id="first", mode=mode, chars=len(SOURCE))
    second = _turn(payloads, second_payload, turn_id="second", mode=mode, chars=len(second_payload["content"]))
    answer_profile = RequestProfile(message_count=1, text_chars=len(answer["content"]), system_chars=0, developer_chars=0)
    history = {}
    if mode == "recorded":
        first.recorded_response_payload_ref = payloads.append(_encode(answer))
        first.recorded_profile = answer_profile
    else:
        history[first.id] = Continuation(_encode(answer), answer_profile)
    session = _session([first, second])
    payloads.seal()
    plugin = _plugin("chat")
    initial = await _prepare(plugin, payloads, session, turn=first)
    first.succeed()
    sent = await _prepare(plugin, payloads, session, history=history)
    repeated = await _prepare(plugin, payloads, session, history=history, attempt=2)
    baseline = await _prepare(_plugin("chat", "none"), payloads, session, history=history)
    prefix = _prefix(initial.payload["messages"][0]["content"])
    assert sent.payload["messages"] == [
        {"role": "user", "content": prefix + SOURCE}, answer, second_payload,
    ]
    assert sent.payload == repeated.payload
    assert sent.encoded.count(_encode(prefix)[1:-1]) == 1
    assert sent.profile.cache_isolation == "first_turn_prefix_sent"
    assert sent.profile.text_chars == baseline.profile.text_chars + len(prefix)
    assert sent.profile.body_bytes == baseline.profile.body_bytes + len(_encode(prefix)[1:-1])
    for turn, source in ((first, first_payload), (second, second_payload)):
        assert turn.reference_output_tokens == 41
        assert turn.estimated_input_tokens == 37
        with payloads.view(turn.request_payload_ref) as original:
            assert bytes(original) == _encode(source)
    assert history == ({first.id: Continuation(_encode(answer), answer_profile)} if mode == "live" else {})


@pytest.mark.parametrize("kind,payload,path", [SNAPSHOTS[0], SNAPSHOTS[1], SNAPSHOTS[3]])
async def test_marker_identity_is_per_executor_trial_and_graph_play(payloads, kind, payload, path):
    turn = _turn(payloads, payload, kind=kind)
    payloads.seal()
    plugin = _plugin(kind)

    async def marker(*, executor=plugin, graph="graph", trial="trial", session_id="root",
                     plan=AttemptPlan(), cache_domain="formal", warmup_metadata=False, cycle=0):
        # AgentX phase belongs to AttemptPlan. The Executor only sees its output budget.
        turn.requested_output_tokens = 2 if plan.output_tokens is None else plan.output_tokens
        session = _session([turn], session_id=session_id, graph_id=graph, warmup=warmup_metadata, cycle=cycle)
        sent = await _prepare(executor, payloads, session, trial_id=trial, cache_domain=cache_domain)
        assert sent.encoded.count(b"[rid:") == 1
        return _prefix(_at(sent.payload, path))

    warmup = await marker(plan=AttemptPlan(phase="warmup", output_tokens=1))
    profiling = await marker(plan=AttemptPlan(phase="profiling"))
    child = await marker(session_id="child", cycle=7)
    other_graph = await marker(graph="other-graph")
    other_trial = await marker(trial="other-trial")
    other_executor = await marker(executor=_plugin(kind))
    service_warmup = await marker(cache_domain="service_warmup")
    assert warmup == profiling == child == await marker(warmup_metadata=True)
    assert len({profiling, other_graph, other_trial, other_executor, service_warmup}) == 5


@pytest.mark.parametrize("isolation", ["none", "salt"])
@pytest.mark.parametrize("kind,payload,path", [SNAPSHOTS[0], SNAPSHOTS[1], SNAPSHOTS[3]])
async def test_other_cache_isolation_modes_do_not_insert_marker(payloads, kind, payload, path, isolation):
    turn = _turn(payloads, payload, kind=kind)
    session = _session([turn])
    payloads.seal()
    sent = await _prepare(_plugin(kind, isolation), payloads, session)
    assert _at(sent.payload, path) == SOURCE
    assert b"[rid:" not in sent.encoded
    assert ("cache_salt" in sent.payload) == (isolation == "salt")
    assert sent.profile.cache_isolation == ("salt_sent" if isolation == "salt" else "disabled")
    assert sent.profile.text_chars == 100


@pytest.mark.parametrize("kind,payload", [
    pytest.param("completion", {"prompt": ["a", "b"]}, id="completion-nontext"),
    pytest.param("chat", {"messages": [{"role": "system", "content": "only system"}]}, id="chat-no-user"),
    pytest.param("chat", {"messages": [
        {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,eA=="}}]},
        {"role": "user", "content": "must not become the first user"},
    ]}, id="chat-first-user-no-text"),
    pytest.param("chat", {"messages": [{"role": "user", "content": None}]}, id="chat-null-content"),
    pytest.param("responses", {"input": [{"role": "system", "content": "only system"}]}, id="responses-no-user"),
    pytest.param("responses", {"input": [
        {"role": "user", "content": [{"type": "input_image", "image_url": "data:image/png;base64,eA=="}]},
        {"role": "user", "content": [{"type": "input_text", "text": "must not be selected"}]},
    ]}, id="responses-first-user-no-text"),
    pytest.param("responses", {"input": [{"role": "user", "content": []}]}, id="responses-empty-content"),
])
async def test_marker_rejects_missing_first_user_text(payloads, kind, payload):
    turn = _turn(payloads, payload, kind=kind)
    session = _session([turn])
    payloads.seal()
    with pytest.raises(ValueError, match="(?i)(user|text|string|prompt|input|content)"):
        await _prepare(_plugin(kind), payloads, session)
    with payloads.view(turn.request_payload_ref) as original:
        assert bytes(original) == _encode(payload)


@pytest.mark.parametrize("mode", ["live", "recorded"])
async def test_chat_history_does_not_skip_a_first_user_without_text(payloads, mode):
    first = _turn(payloads, {"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,eA=="}},
    ]}, turn_id="first", mode=mode)
    second = _turn(payloads, {"role": "user", "content": SOURCE}, turn_id="second", mode=mode)
    answer = _encode({"role": "assistant", "content": "answer"})
    history = {}
    if mode == "recorded":
        first.recorded_response_payload_ref = payloads.append(answer)
    else:
        history[first.id] = Continuation(answer)
    first.succeed()
    session = _session([first, second])
    payloads.seal()
    with pytest.raises(ValueError, match="(?i)(user|text|string|content)"):
        await _prepare(_plugin("chat"), payloads, session, history=history)


@pytest.mark.parametrize("module", [openai_embeddings, rerank])
def test_non_generation_protocols_reject_first_turn_prefix(module):
    with pytest.raises(ValueError, match="(?i)(cache_isolation|first_turn_prefix|support)"):
        module.validate({
            "base_url": "http://127.0.0.1:1",
            "model": "model",
            "cache_isolation": "first_turn_prefix",
        })


@pytest.mark.parametrize("module", [openai_chat, openai_completions, openai_responses, openai_embeddings, rerank])
@pytest.mark.parametrize("mode", [True, None, 0, [], {}, "unknown", "first_turn_suffix"])
def test_cache_isolation_rejects_invalid_types_and_modes(module, mode):
    with pytest.raises(ValueError, match="cache_isolation"):
        module.validate({
            "base_url": "http://127.0.0.1:1",
            "model": "model",
            "cache_isolation": mode,
        })


@pytest.mark.parametrize("kind,payload", [
    ("completion", {"prompt": SOURCE}),
    ("responses", {"input": SOURCE}),
])
@pytest.mark.parametrize("isolation", ["none", "salt", "first_turn_prefix"])
async def test_preparation_failure_releases_mmap_while_error_is_retained(payloads, kind, payload, isolation):
    turn = _turn(payloads, payload, kind=kind)
    session = _session([turn])
    session.metadata.update(tool_content="text", converted_tool_calls=-1)
    payloads.seal()
    with pytest.raises(ValueError, match="converted tool counts") as failure:
        await _prepare(_plugin(kind, isolation), payloads, session)
    assert failure.value.__traceback__ is not None
    payloads.close()
