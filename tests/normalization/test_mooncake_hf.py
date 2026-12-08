"""HF Mooncake trajectory splits: recorded prefixes, not FAST'25 hash blocks."""

import json
from pathlib import Path

import pytest
import yaml

from perf_benchmark.plugins.metrics.standard.catalog import METRIC_CATALOG
from perf_benchmark.plugins.metrics.standard.distribution_calculations import (
    FORMULA_VERSION as LATENCY_FORMULA,
)
from perf_benchmark.plugins.metrics.standard.goodput import FORMULA_VERSION as GOODPUT_FORMULA
from perf_benchmark.plugins.normalization.mooncake import (
    parse_settings as parse_mooncake_settings,
)
from perf_benchmark.plugins.normalization.mooncake_hf import (
    MooncakeHFNormalization,
    parse_settings,
)
from perf_benchmark.plugins.normalization.tokenize_prompt import TokenizePromptNormalization
from perf_benchmark.plugins.saver.sqlite.schema import MEASUREMENT_CONTRACT

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "examples" / "data" / "mooncake-hf-trajectory.jsonl"
EXAMPLE = ROOT / "examples" / "mooncake-hf-trajectory.yaml"

_CALL = {
    "id": "call_1",
    "type": "function",
    "index": 0,
    "function": {"name": "lookup", "arguments": "{\"q\":1}"},
}


def _plugin(settings=None):
    return MooncakeHFNormalization(parse_settings(settings or {}))


def _trajectory():
    return {
        "session_id": "traj-1",
        "output_length": 16,
        "tools": [{"type": "function", "function": {"name": "lookup"}}],
        "messages": [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "look"},
            {"role": "assistant", "content": None, "tool_calls": [_CALL]},
            {"role": "tool", "tool_call_id": "call_1", "content": "RECORDED_TOOL"},
            {"role": "assistant", "content": "RECORDED_ASSISTANT"},
            {"role": "tool", "tool_call_id": "call_1", "content": "trailing-not-sent"},
        ],
    }


def _messages(draft):
    return draft.request["messages"]


def test_assistant_boundaries_keep_recorded_prefixes_only():
    drafts = list(_plugin().normalize_record(_trajectory(), 0))
    assert [draft.turn_id for draft in drafts] == ["traj-1:turn-1", "traj-1:turn-2"]
    assert [len(_messages(draft)) for draft in drafts] == [2, 4]
    assert [message["role"] for message in _messages(drafts[0])] == ["system", "user"]
    assert [message["role"] for message in _messages(drafts[1])] == [
        "system", "user", "assistant", "tool",
    ]
    recorded_call = _messages(drafts[1])[2]["tool_calls"][0]
    assert "index" not in recorded_call
    assert recorded_call["function"]["arguments"] == "{\"q\":1}"
    assert "content" not in _messages(drafts[1])[2]
    assert _messages(drafts[1])[3]["content"] == "RECORDED_TOOL"
    assert all(
        message.get("content") != "RECORDED_ASSISTANT" for draft in drafts for message in _messages(draft)
    )
    assert all(
        message.get("content") != "trailing-not-sent" for draft in drafts for message in _messages(draft)
    )
    assert all(draft.requested_output_tokens == 16 for draft in drafts)
    assert all(draft.metadata["output_length_scope"] == "trajectory" for draft in drafts)
    assert all(draft.metadata["trajectory_steps"] == 2 for draft in drafts)
    assert [draft.metadata["trajectory_step"] for draft in drafts] == [0, 1]


def test_tool_call_only_assistant_is_a_boundary_and_not_sent():
    row = {
        "session_id": "tools-only",
        "messages": [
            {"role": "user", "content": "go"},
            {"role": "assistant", "tool_calls": [_CALL]},
        ],
    }
    drafts = list(_plugin().normalize_record(row, 3))
    assert len(drafts) == 1
    assert _messages(drafts[0]) == [{"role": "user", "content": "go"}]
    assert drafts[0].context_mode == "snapshot"
    assert drafts[0].input_kind == "chat"
    assert drafts[0].recorded_response is None
    assert drafts[0].created_at is None


def test_later_prefix_contains_recorded_history_not_a_live_placeholder():
    drafts = list(_plugin().normalize_record(_trajectory(), 0))
    later = drafts[1]
    assert later.context_mode == "snapshot"
    assert later.recorded_response is None
    encoded = json.dumps(later.request)
    assert "RECORDED_TOOL" in encoded
    assert "RECORDED_ASSISTANT" not in encoded
    assert "LIVE" not in encoded
    assert later.request["tools"][0]["function"]["name"] == "lookup"
    assert "model" not in later.request
    assert "max_tokens" not in later.request


def test_rejects_empty_missing_assistant_and_empty_prefix():
    plugin = _plugin()
    with pytest.raises(ValueError, match="nonempty list"):
        list(plugin.normalize_record({"session_id": "e", "messages": []}, 0))
    with pytest.raises(ValueError, match="no assistant"):
        list(plugin.normalize_record({
            "session_id": "u",
            "messages": [{"role": "user", "content": "only"}],
        }, 1))
    with pytest.raises(ValueError, match="empty input prefix"):
        list(plugin.normalize_record({
            "session_id": "z",
            "messages": [{"role": "assistant", "content": "first"}],
        }, 2))
    assert plugin._seen_session_ids == set()


def test_duplicate_session_id_fails_and_missing_id_is_stable():
    plugin = _plugin()
    row = {"messages": [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}]}
    first = list(plugin.normalize_record({**row, "session_id": 7}, 4))
    assert first[0].session_id == "7"
    generated = list(plugin.normalize_record(dict(row), 5))
    assert generated[0].session_id == "hf-row-5"
    with pytest.raises(ValueError, match="duplicate session_id"):
        list(plugin.normalize_record({**row, "session_id": "7"}, 6))
    with pytest.raises(ValueError, match="nonempty string or integer"):
        list(plugin.normalize_record({**row, "session_id": ""}, 7))
    with pytest.raises(ValueError, match="nonempty string or integer"):
        list(plugin.normalize_record({**row, "session_id": True}, 8))


def test_filters_run_before_duplicate_check_and_are_case_sensitive():
    plugin = _plugin({"filters": {"meta.kind": "agent", "n": "2", "flag": "true"}})
    kept = {
        "meta": {"kind": "agent"},
        "n": 2,
        "flag": True,
        "session_id": "same",
        "messages": [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}],
    }
    assert list(plugin.normalize_record({**kept, "meta": {"kind": "Agent"}}, 0)) == []
    assert list(plugin.normalize_record({**kept, "session_id": "same"}, 1))
    other = list(plugin.normalize_record({**kept, "session_id": "other"}, 2))
    assert other[0].session_id == "other"
    with pytest.raises(ValueError, match="duplicate session_id"):
        list(plugin.normalize_record(kept, 3))
    with pytest.raises(ValueError, match="does not exist"):
        list(plugin.normalize_record({"session_id": "x", "messages": []}, 4))


def test_filter_spellings_accept_json_and_reject_non_strings():
    row = {
        "session_id": "s",
        "blob": {"b": 1},
        "items": [1, 2],
        "messages": [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}],
    }
    assert list(_plugin({"filters": {"blob": '{"b":1}'}}).normalize_record(row, 0))
    assert list(_plugin({"filters": {"items": "[1,2]"}}).normalize_record(row, 1))
    assert list(_plugin({"filters": {"flag": "None"}}).normalize_record({**row, "flag": None}, 2))
    assert list(_plugin({"filters": {"flag": "null"}}).normalize_record({**row, "flag": None}, 3))
    with pytest.raises(TypeError, match="filter values must be strings"):
        parse_settings({"filters": {"n": 1}})
    with pytest.raises(ValueError, match="unknown mooncake_hf field_mapping target"):
        parse_settings({"field_mapping": {"prompt": "text"}})


def test_mapping_reshapes_canonical_fields_and_extra_params():
    plugin = _plugin({"field_mapping": {
        "session_id": "sid",
        "messages": "trajectory",
        "tools": "fns",
        "output_length": "budget",
        "extra": "params",
        "extra.temperature": "sampling.temp",
    }})
    row = {
        "sid": "mapped",
        "trajectory": json.dumps([
            {"role": "user", "content": "q"},
            {"role": "assistant", "content": "a"},
        ]),
        "fns": [{"type": "function", "function": {"name": "echo"}}],
        "budget": 9,
        "params": {"top_p": 0.5, "max_tokens": 99},
        "sampling": {"temp": 0.2},
    }
    draft = list(plugin.normalize_record(row, 0))[0]
    assert draft.session_id == "mapped"
    assert _messages(draft) == [{"role": "user", "content": "q"}]
    assert draft.request["tools"][0]["function"]["name"] == "echo"
    assert draft.request["top_p"] == 0.5
    assert draft.request["temperature"] == 0.2
    assert draft.requested_output_tokens == 9
    assert "max_tokens" not in draft.request
    assert draft.metadata["output_length_source"] == "output_length"


def test_output_length_falls_back_once_per_trajectory_and_extra_cannot_override():
    messages = [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}]
    from_max = list(_plugin().normalize_record({
        "session_id": "m",
        "messages": messages,
        "extra": {"max_completion_tokens": 5, "temperature": 0.1, "stream": False},
    }, 0))
    assert from_max[0].requested_output_tokens == 5
    assert from_max[0].metadata["output_length_source"] == "max_completion_tokens"
    assert from_max[0].request == {
        "messages": [{"role": "user", "content": "q"}],
        "temperature": 0.1,
    }
    plugin = _plugin()
    for name in ("messages", "input", "model", "tools"):
        with pytest.raises(ValueError, match="must not override"):
            list(plugin.normalize_record({
                "session_id": name,
                "messages": messages,
                "extra": {name: "nope"},
            }, 1))
    with pytest.raises(ValueError, match="positive integer"):
        list(plugin.normalize_record({
            "session_id": "bad",
            "messages": messages,
            "output_length": True,
        }, 2))


def test_filtered_duplicate_session_does_not_block_the_kept_row():
    plugin = _plugin({"filters": {"keep": "yes"}})
    row = {
        "keep": "no",
        "session_id": "s1",
        "messages": [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}],
    }
    assert list(plugin.normalize_record(row, 0)) == []
    kept = list(plugin.normalize_record({**row, "keep": "yes"}, 1))
    assert kept[0].session_id == "s1"


def test_shipped_fixture_matches_the_example_recipe():
    config = yaml.safe_load(EXAMPLE.read_text())
    pipeline = config["pipeline"]
    assert pipeline["loader"]["plugin"] == "hf-datasets"
    assert pipeline["loader"]["settings"]["split"] == "train"
    assert pipeline["normalization"]["plugin"] == "mooncake_hf"
    assert pipeline["executor"]["plugin"] == "openai-chat"
    assert pipeline["scheduler"]["plugin"] == "session-closed-loop"
    assert pipeline["scheduler"]["settings"]["stop"] == {"session_count": 2}
    plugin = _plugin(pipeline["normalization"]["settings"])
    rows = [json.loads(line) for line in FIXTURE.read_text().splitlines() if line.strip()]
    drafts = [
        draft
        for index, row in enumerate(rows)
        for draft in plugin.normalize_record(row, index)
    ]
    by_session = {}
    for draft in drafts:
        by_session.setdefault(draft.session_id, []).append(draft)
    assert list(by_session) == ["s1", "s2"]
    assert [len(by_session["s1"]), len(by_session["s2"])] == [2, 1]
    assert by_session["s1"][1].request["messages"][3]["content"] == "4"
    assert all(
        message.get("content") != "trailing-not-sent"
        for draft in by_session["s1"] for message in draft.request["messages"]
    )
    assert "index" not in by_session["s1"][1].request["messages"][2]["tool_calls"][0]
    assert by_session["s2"][0].request["temperature"] == 0
    assert all(draft.requested_output_tokens == 24 for draft in drafts)
    assert all(draft.input_kind == "chat" and draft.context_mode == "snapshot" for draft in drafts)
    assert all(draft.created_at is None for draft in drafts)


def _prepared_mooncake(block, kind="completion"):
    request = (
        {"prompt": "sample text"} if kind == "completion"
        else {"messages": [{"role": "user", "content": "sample text"}]}
    )
    return {
        "artifact_version": 2,
        "trace_source": "mooncake",
        "session_id": "one",
        "turn_id": "one:0",
        "turn_order_key": 0,
        "created_at": "2024-05-10T00:00:00+00:00",
        "input_kind": kind,
        "request_json": json.dumps(request),
        "input_tokens": 3,
        "source_output_tokens": 2,
        "requested_output_tokens": 2,
        "metadata_json": json.dumps({"source_block_size": block}),
        "causal_json": None,
    }


def test_fast25_mooncake_still_requires_512_token_completion_blocks():
    with pytest.raises(ValueError, match="no settings"):
        parse_mooncake_settings({"source_block_size": 16})
    from perf_benchmark.plugins.normalization.mooncake import MooncakeNormalization

    plugin = MooncakeNormalization(parse_mooncake_settings({}))
    with pytest.raises(ValueError, match="512-token"):
        list(plugin.normalize_record(_prepared_mooncake(16), 0))
    with pytest.raises(ValueError, match="512-token"):
        list(plugin.normalize_record(_prepared_mooncake(512, kind="chat"), 1))
    draft = list(plugin.normalize_record(_prepared_mooncake(512), 2))[0]
    assert draft.input_kind == "completion"
    assert draft.metadata["source_block_size"] == 512


def test_formula_pins_and_neighbor_plugins_stay_put():
    assert LATENCY_FORMULA == "standard-window-v15"
    assert MEASUREMENT_CONTRACT == "standard-window-v15"
    assert GOODPUT_FORMULA == "serving-goodput-v2"
    assert {
        "prefix_cache_query_tokens",
        "prefix_cache_hit_tokens",
        "prefix_cache_hit_rate",
    } <= set(METRIC_CATALOG)
    assert TokenizePromptNormalization.__name__ == "TokenizePromptNormalization"
