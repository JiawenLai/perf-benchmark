from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
import yaml

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import LoaderContext, NormalizationContext
from perf_benchmark.pipeline.contracts.normalization import TurnDraft
from perf_benchmark.pipeline.preparation.datasets import LoaderHost
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.preparation.streaming import NormalizationHost
from perf_benchmark.plugins import create_registry
from perf_benchmark.plugins.loader.hf_datasets import HFDatasetsLoader
from perf_benchmark.plugins.loader.hf_datasets import parse_settings as parse_loader_settings
from perf_benchmark.plugins.normalization.cruxeval import (
    CRUXEvalNormalization,
    parse_settings as parse_cruxeval_settings,
)
from perf_benchmark.plugins.normalization.frames import (
    FramesNormalization,
    parse_settings as parse_frames_settings,
)
from perf_benchmark.plugins.normalization.helpsteer3 import (
    HelpSteer3Normalization,
    parse_settings as parse_helpsteer_settings,
)
from perf_benchmark.plugins.normalization.longwriter import (
    LongWriterNormalization,
    parse_settings as parse_longwriter_settings,
)

ROOT = Path(__file__).resolve().parents[2]
_PLUGINS = ("frames", "longwriter", "helpsteer3", "cruxeval")
_EXAMPLES = ("frames", "longwriter", "helpsteer3", "cruxeval")
_FRAMES = {"split": "test"}
_LONGWRITER = {"split": "train", "max_rows": 8}
_HELPSTEER = {"config": "preference", "split": "validation", "on_tie": "skip"}
_CRUXEVAL = {"split": "test", "mode": "predict_output"}


def _rows(name: str) -> list[dict]:
    path = ROOT / "examples" / "data" / name
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _assistant(record: dict) -> str:
    return record["messages"][-1]["content"]


def test_catalog_resolves_day6_plugins() -> None:
    registry = create_registry()
    names = registry.names("normalization")
    assert len(names) == 43
    for name in _PLUGINS:
        spec = registry.resolve("normalization", name)
        assert spec.stage == "normalization"
        assert spec.name == name
        assert name in names
    assert registry.names("scheduler") == (
        "agentx-replay", "session-closed-loop", "session-open-loop",
        "trace-causal", "trace-timeline", "turn-closed-loop", "turn-open-loop",
    )
    assert registry.names("metrics") == ("standard",)
    assert registry.names("saver") == ("sqlite",)


def test_example_configs_bind_day6_plugins() -> None:
    registry = create_registry()
    for name in _EXAMPLES:
        config = yaml.safe_load((ROOT / "examples" / f"{name}.yaml").read_text())
        bound = registry.bind_pipeline(config["pipeline"])
        assert bound["normalization"].name == name


def test_docs_name_sources_licenses_archive_and_fixtures() -> None:
    catalog = (ROOT / "docs" / "dataset-plugins.md").read_text()
    guide = (ROOT / "docs" / "user-guide.md").read_text()
    archive = (ROOT / "repository" / "datasets" / "README.md").read_text()
    for plugin in _PLUGINS:
        assert plugin in catalog
        assert plugin in guide
        assert plugin in archive
    for source in (
        "https://huggingface.co/datasets/google/frames-benchmark",
        "https://huggingface.co/datasets/zai-org/LongWriter-6k",
        "https://huggingface.co/datasets/nvidia/HelpSteer3",
        "https://huggingface.co/datasets/cruxeval-org/cruxeval",
    ):
        assert source in catalog
    assert "Apache-2.0" in catalog
    assert "CC-BY-4.0" in catalog
    assert "MIT" in catalog
    mac_archive = "/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/repository/datasets"
    assert mac_archive in catalog
    assert mac_archive in archive
    assert "repository/datasets" in catalog
    assert "repository/datasets" in archive
    assert "max_osl" in catalog
    assert "Unnamed: 0" in catalog
    assert "Prompt" in catalog
    assert "不是 CLEAR 的唯一语料" in catalog
    assert "max_rows" in catalog
    assert "predict_output" in catalog
    assert "on_tie" in catalog
    assert "hotpot_qa" in catalog.split("## `frames`", 1)[1].split("## `longwriter`", 1)[0]
    longwriter = catalog.split("## `longwriter`", 1)[1].split("## `helpsteer3`", 1)[0]
    assert "longbench_v1" in longwriter
    helpsteer = catalog.split("## `helpsteer3`", 1)[1].split("## `cruxeval`", 1)[0]
    assert "arena_hard" in helpsteer
    assert "helpsteer3/preference/{split}/{source_order}" in helpsteer
    assert "CC-BY-4.0" in helpsteer
    assert "-3" in helpsteer
    assert "individual_preference" in helpsteer
    crux = catalog.split("## `cruxeval`", 1)[1]
    assert "livecodebench" in crux
    assert "mbpp" in crux
    assert "bigcodebench" in crux
    assert "ds1000" in crux
    assert "cruxeval/test/{id}" in crux
    assert "json.loads" in crux
    assert "MIT" in crux


def test_frames_records_answer_and_keeps_wiki_links_out_of_the_request() -> None:
    assert parse_frames_settings({}) == {"split": "test", "max_rows": None}
    assert parse_frames_settings({"max_rows": 2})["max_rows"] == 2
    with pytest.raises(ValueError, match="split"):
        parse_frames_settings({"split": "train"})
    with pytest.raises(ValueError, match="max_rows"):
        parse_frames_settings({"max_rows": 0})
    with pytest.raises(ValueError, match="unknown frames"):
        parse_frames_settings({"fetch_wiki": True})
    plugin = FramesNormalization(parse_frames_settings(_FRAMES))
    rows = _rows("frames.jsonl")
    assert len(rows) >= 3
    drafts = [list(plugin.normalize_record(record, index))[0] for index, record in enumerate(rows)]
    assert all(isinstance(draft, TurnDraft) for draft in drafts)
    first = drafts[0]
    assert first.session_id == "frames/test/0"
    assert first.turn_id == "frames/test/0:turn-1"
    assert first.turn_order_key == 0
    assert "tools" not in first.request
    assert first.request["messages"] == [{
        "role": "user",
        "content": rows[0]["Prompt"],
    }]
    assert first.recorded_response == {
        "role": "assistant",
        "content": "ANSWER_SENTINEL_DO_NOT_SEND",
    }
    blob = json.dumps(first.request)
    assert "ANSWER_SENTINEL_DO_NOT_SEND" not in blob
    assert "WIKI_SENTINEL_DO_NOT_FETCH" not in blob
    assert "Unnamed: 0" not in blob
    assert drafts[1].session_id == "frames/test/1"
    assert drafts[2].session_id == "frames/test/2"
    unlabeled = {key: value for key, value in rows[0].items() if key != "Unnamed: 0"}
    hashed = list(plugin.normalize_record(unlabeled, 9))[0]
    digest = hashlib.sha256(rows[0]["Prompt"].encode()).hexdigest()
    assert hashed.session_id == f"frames/test/{digest}"
    with pytest.raises(TypeError, match="Unnamed: 0"):
        list(plugin.normalize_record({**rows[0], "Unnamed: 0": -1}, 10))
    with pytest.raises(TypeError, match="Unnamed: 0"):
        list(plugin.normalize_record({**rows[0], "Unnamed: 0": True}, 11))
    assert first.metadata["wikipedia_links"] == [
        "https://en.wikipedia.org/wiki/WIKI_SENTINEL_DO_NOT_FETCH",
    ]
    assert first.metadata["wiki_links"] == rows[0]["wiki_links"]
    assert first.metadata["reasoning_types"] == "Multiple constraints"
    assert first.metadata["license"] == "apache-2.0"
    assert drafts[1].metadata["wiki_links"] == rows[1]["wiki_links"]
    assert "wikipedia_links" not in drafts[2].metadata
    assert "wiki_links" not in drafts[2].metadata
    capped = FramesNormalization(parse_frames_settings({"max_rows": 1}))
    assert list(capped.normalize_record(rows[1], 1)) == []
    assert list(capped.normalize_record(rows[0], 0))[0].session_id == "frames/test/0"


def test_frames_rejects_missing_prompt_answer_and_bad_links() -> None:
    plugin = FramesNormalization(parse_frames_settings({}))
    record = _rows("frames.jsonl")[0]
    with pytest.raises(ValueError, match="Prompt"):
        list(plugin.normalize_record({**record, "Prompt": ""}, 0))
    missing = dict(record)
    del missing["Answer"]
    with pytest.raises(ValueError, match="Answer"):
        list(plugin.normalize_record(missing, 1))
    with pytest.raises(ValueError, match="Answer"):
        list(plugin.normalize_record({**record, "Answer": 1}, 2))
    with pytest.raises(TypeError, match="wikipedia_link_1"):
        list(plugin.normalize_record({**record, "wikipedia_link_1": 1}, 3))
    with pytest.raises(TypeError, match="wiki_links"):
        list(plugin.normalize_record({**record, "wiki_links": 1}, 4))
    with pytest.raises(ValueError, match="wiki_links"):
        list(plugin.normalize_record({**record, "wiki_links": [""]}, 5))
    with pytest.raises(TypeError, match="reasoning_types"):
        list(plugin.normalize_record({**record, "reasoning_types": ["Multiple constraints"]}, 6))


def test_longwriter_requires_a_gate_and_records_the_assistant() -> None:
    with pytest.raises(ValueError, match="max_rows or max_osl"):
        parse_longwriter_settings({})
    assert parse_longwriter_settings({"max_rows": 2}) == {
        "split": "train",
        "max_rows": 2,
        "max_osl": None,
    }
    assert parse_longwriter_settings({"max_osl": 32})["max_rows"] is None
    example = yaml.safe_load((ROOT / "examples" / "longwriter.yaml").read_text())
    example_rows = example["pipeline"]["normalization"]["settings"]["max_rows"]
    assert isinstance(example_rows, int) and 0 < example_rows <= 200
    with pytest.raises(ValueError, match="split"):
        parse_longwriter_settings({"split": "test", "max_rows": 1})
    with pytest.raises(ValueError, match="max_rows"):
        parse_longwriter_settings({"max_rows": True})
    with pytest.raises(ValueError, match="max_osl"):
        parse_longwriter_settings({"max_osl": 0})
    with pytest.raises(ValueError, match="unknown longwriter"):
        parse_longwriter_settings({"max_rows": 1, "max_assistant_chars": 10})
    plugin = LongWriterNormalization(parse_longwriter_settings(_LONGWRITER))
    rows = _rows("longwriter.jsonl")
    assert len(rows) >= 3
    assert len(_assistant(rows[0])) < 20
    assert len(_assistant(rows[1])) > 20
    drafts = [list(plugin.normalize_record(record, index))[0] for index, record in enumerate(rows)]
    assert drafts[0].session_id == "longwriter/train/0"
    assert drafts[0].turn_id == "longwriter/train/0:turn-1"
    assert drafts[0].turn_order_key == 0
    assert "tools" not in drafts[0].request
    assert drafts[0].request["messages"] == [{"role": "user", "content": "Write a short note about rain."}]
    assert drafts[0].recorded_response == {"role": "assistant", "content": "Short note."}
    assert "Short note." not in json.dumps(drafts[0].request)
    assert drafts[1].request["messages"][0] == {"role": "system", "content": "SYSTEM_SENTINEL"}
    assert drafts[1].request["messages"][1]["role"] == "user"
    assert all(message["role"] != "assistant" for message in drafts[1].request["messages"])
    assert "ASSISTANT_SENTINEL_DO_NOT_SEND" not in json.dumps(drafts[1].request)
    assert drafts[1].recorded_response["content"].startswith("ASSISTANT_SENTINEL_DO_NOT_SEND")
    assert [message["role"] for message in drafts[2].request["messages"]] == ["user", "user"]
    assert drafts[0].metadata["license"] == "apache-2.0"
    capped = LongWriterNormalization(parse_longwriter_settings({"max_rows": 1}))
    assert list(capped.normalize_record({"messages": "not-a-list"}, 1)) == []
    assert list(capped.normalize_record(rows[0], 0))[0].session_id == "longwriter/train/0"
    filtered = LongWriterNormalization(parse_longwriter_settings({"max_osl": 20}))
    assert len(list(filtered.normalize_record(rows[0], 0))) == 1
    assert list(filtered.normalize_record(rows[1], 1)) == []
    assert list(filtered.normalize_record(rows[2], 2)) == []
    both = LongWriterNormalization(parse_longwriter_settings({
        "max_rows": 2,
        "max_osl": 20,
    }))
    assert len(list(both.normalize_record(rows[0], 0))) == 1
    assert list(both.normalize_record(rows[1], 1)) == []
    assert list(both.normalize_record(rows[2], 2)) == []


def test_longwriter_rejects_bad_messages() -> None:
    plugin = LongWriterNormalization(parse_longwriter_settings({"max_rows": 8}))
    with pytest.raises(ValueError, match="messages"):
        list(plugin.normalize_record({"messages": []}, 0))
    with pytest.raises(TypeError, match="messages"):
        list(plugin.normalize_record({"messages": ["user"]}, 1))
    with pytest.raises(ValueError, match="user"):
        list(plugin.normalize_record({
            "messages": [{"role": "assistant", "content": "only"}],
        }, 2))
    with pytest.raises(ValueError, match="assistant"):
        list(plugin.normalize_record({
            "messages": [
                {"role": "user", "content": "one"},
                {"role": "assistant", "content": "two"},
                {"role": "user", "content": "three"},
            ],
        }, 3))
    with pytest.raises(ValueError, match="assistant"):
        list(plugin.normalize_record({
            "messages": [
                {"role": "user", "content": "one"},
                {"role": "assistant", "content": "two"},
                {"role": "assistant", "content": "three"},
            ],
        }, 4))
    kept = list(plugin.normalize_record({
        "messages": [
            {"role": "tool", "content": "TOOL_STAYS"},
            {"role": "user", "content": "ask"},
            {"role": "assistant", "content": "x"},
        ],
    }, 5))[0]
    assert kept.request["messages"][0] == {"role": "tool", "content": "TOOL_STAYS"}
    assert all(message["role"] != "assistant" for message in kept.request["messages"])
    with pytest.raises(ValueError, match="content"):
        list(plugin.normalize_record({
            "messages": [{"role": "user", "content": ""}, {"role": "assistant", "content": "x"}],
        }, 6))
    with pytest.raises(ValueError, match="assistant content"):
        list(plugin.normalize_record({
            "messages": [{"role": "user", "content": "ask"}, {"role": "assistant", "content": 22000}],
        }, 7))


def test_helpsteer3_preference_scores_and_tie_skip() -> None:
    assert parse_helpsteer_settings({}) == {
        "config": "preference",
        "split": "validation",
        "on_tie": "skip",
        "max_rows": None,
    }
    with pytest.raises(ValueError, match="config"):
        parse_helpsteer_settings({"config": "feedback"})
    with pytest.raises(ValueError, match="config"):
        parse_helpsteer_settings({"config": "edit"})
    with pytest.raises(ValueError, match="split"):
        parse_helpsteer_settings({"split": "test"})
    with pytest.raises(ValueError, match="max_rows"):
        parse_helpsteer_settings({"split": "train"})
    assert parse_helpsteer_settings({"on_tie": "response1"})["on_tie"] == "response1"
    assert parse_helpsteer_settings({"on_tie": "response2"})["on_tie"] == "response2"
    with pytest.raises(ValueError, match="on_tie"):
        parse_helpsteer_settings({"on_tie": "error"})
    with pytest.raises(ValueError, match="unknown helpsteer3"):
        parse_helpsteer_settings({"response": "both"})
    plugin = HelpSteer3Normalization(parse_helpsteer_settings(_HELPSTEER))
    rows = _rows("helpsteer3.jsonl")
    assert [row["overall_preference"] for row in rows] == [-2, 3, 0, -1]
    negative = list(plugin.normalize_record(rows[0], 0))[0]
    positive = list(plugin.normalize_record(rows[1], 1))[0]
    assert list(plugin.normalize_record(rows[2], 2)) == []
    negative_again = list(plugin.normalize_record(rows[3], 3))[0]
    assert negative.session_id == "helpsteer3/preference/validation/0"
    assert negative.turn_id == "helpsteer3/preference/validation/0:turn-1"
    assert negative.turn_order_key == 0
    assert "tools" not in negative.request
    assert negative.request["messages"] == [{"role": "user", "content": "Name a primary color."}]
    assert "EXTRA_NAME_DO_NOT_SEND" not in json.dumps(negative.request)
    assert negative.recorded_response == {"role": "assistant", "content": "NEG_RECORDED blue"}
    assert negative.metadata["chosen"] == "response1"
    assert negative.metadata["overall_preference"] == -2
    assert negative.metadata["license"] == "cc-by-4.0"
    assert negative.metadata["domain"] == "general"
    request_blob = json.dumps(negative.request)
    assert "LOSER_RESPONSE2_DO_NOT_SEND" not in request_blob
    assert "INDIVIDUAL_SENTINEL_DO_NOT_SEND" not in request_blob
    assert "NEG_RECORDED blue" not in request_blob
    assert negative.metadata["individual_preference"] == [{
        "score": -2,
        "reasoning": "INDIVIDUAL_SENTINEL_DO_NOT_SEND",
    }]
    assert "LOSER_RESPONSE2_DO_NOT_SEND" not in json.dumps(negative.metadata)
    assert positive.request["messages"][0] == {"role": "system", "content": "SYSTEM_SENTINEL"}
    assert positive.request["messages"][2] == {"role": "assistant", "content": "HISTORY_ASSISTANT_STAYS"}
    assert positive.recorded_response["content"] == "POS_RECORDED two"
    assert positive.metadata["chosen"] == "response2"
    assert "LOSER_RESPONSE1_DO_NOT_SEND" not in json.dumps(positive.request)
    assert "POS_RECORDED two" not in json.dumps(positive.request)
    assert "INDIVIDUAL_SENTINEL_DO_NOT_SEND" not in json.dumps(positive.request)
    assert "INDIVIDUAL_SENTINEL_DO_NOT_SEND" in json.dumps(positive.metadata)
    assert negative_again.metadata["chosen"] == "response1"
    assert negative_again.recorded_response["content"] == "NEG2_RECORDED otter"
    assert "individual_preference" not in negative_again.metadata
    forced = HelpSteer3Normalization(parse_helpsteer_settings({
        **_HELPSTEER,
        "on_tie": "response2",
    }))
    still_negative = list(forced.normalize_record(rows[0], 0))[0]
    assert still_negative.metadata["chosen"] == "response1"
    assert still_negative.recorded_response["content"] == "NEG_RECORDED blue"
    tie_second = list(forced.normalize_record(rows[2], 2))[0]
    assert tie_second.session_id == "helpsteer3/preference/validation/2"
    assert tie_second.recorded_response["content"] == "TIE_RESPONSE2_DO_NOT_SEND"
    assert "TIE_RESPONSE1_DO_NOT_SEND" not in json.dumps(tie_second.request)
    assert "TIE_REASON_DO_NOT_SEND" not in json.dumps(tie_second.request)
    assert "TIE_REASON_DO_NOT_SEND" in json.dumps(tie_second.metadata)
    tie_first = HelpSteer3Normalization(parse_helpsteer_settings({"on_tie": "response1"}))
    kept_tie = list(tie_first.normalize_record(rows[2], 2))[0]
    assert kept_tie.recorded_response["content"] == "TIE_RESPONSE1_DO_NOT_SEND"
    assert "TIE_RESPONSE2_DO_NOT_SEND" not in json.dumps(kept_tie.request)
    train = HelpSteer3Normalization(parse_helpsteer_settings({"split": "train", "max_rows": 1}))
    assert list(train.normalize_record(rows[0], 0))[0].session_id == "helpsteer3/preference/train/0"
    assert list(train.normalize_record({"context": []}, 1)) == []


def test_helpsteer3_rejects_invalid_context_responses_and_scores() -> None:
    plugin = HelpSteer3Normalization(parse_helpsteer_settings({}))
    record = _rows("helpsteer3.jsonl")[0]
    with pytest.raises(ValueError, match="context"):
        list(plugin.normalize_record({**record, "context": []}, 0))
    with pytest.raises(TypeError, match="context"):
        list(plugin.normalize_record({**record, "context": "not-a-list"}, 1))
    with pytest.raises(ValueError, match="role"):
        list(plugin.normalize_record({
            **record,
            "context": [{"role": "tool", "content": "no"}],
        }, 2))
    with pytest.raises(ValueError, match="user"):
        list(plugin.normalize_record({
            **record,
            "context": [{"role": "system", "content": "only"}],
        }, 3))
    with pytest.raises(ValueError, match="response1"):
        list(plugin.normalize_record({**record, "response1": ""}, 4))
    missing = dict(record)
    del missing["response2"]
    with pytest.raises(ValueError, match="response2"):
        list(plugin.normalize_record(missing, 5))
    with pytest.raises(TypeError, match="overall_preference"):
        list(plugin.normalize_record({**record, "overall_preference": "1"}, 6))
    with pytest.raises(TypeError, match="overall_preference"):
        list(plugin.normalize_record({**record, "overall_preference": True}, 7))
    with pytest.raises(TypeError, match="overall_preference"):
        list(plugin.normalize_record({**record, "overall_preference": 1.5}, 8))
    with pytest.raises(ValueError, match="overall_preference"):
        list(plugin.normalize_record({**record, "overall_preference": 4}, 9))
    with pytest.raises(ValueError, match="overall_preference"):
        list(plugin.normalize_record({**record, "overall_preference": -4}, 10))
    tie = _rows("helpsteer3.jsonl")[2]
    with pytest.raises(ValueError, match="response1"):
        list(plugin.normalize_record({**tie, "response1": ""}, 11))
    with pytest.raises(ValueError, match="domain"):
        list(plugin.normalize_record({**tie, "domain": ""}, 12))
    score_one = {**record, "overall_preference": 1, "response2": "CHOSEN_ONE"}
    chosen = list(plugin.normalize_record(score_one, 13))[0]
    assert chosen.metadata["chosen"] == "response2"
    assert chosen.recorded_response["content"] == "CHOSEN_ONE"
    with pytest.raises(TypeError, match="individual_preference"):
        list(plugin.normalize_record({**record, "individual_preference": {1}}, 14))


def test_cruxeval_records_gold_and_does_not_execute() -> None:
    assert parse_cruxeval_settings({}) == {
        "split": "test",
        "mode": "predict_output",
        "max_rows": None,
    }
    assert parse_cruxeval_settings({"mode": "predict_input"})["mode"] == "predict_input"
    with pytest.raises(ValueError, match="mode"):
        parse_cruxeval_settings({"mode": "execute"})
    with pytest.raises(ValueError, match="split"):
        parse_cruxeval_settings({"split": "train"})
    with pytest.raises(ValueError, match="max_rows"):
        parse_cruxeval_settings({"max_rows": False})
    with pytest.raises(ValueError, match="unknown cruxeval"):
        parse_cruxeval_settings({"execute": True})
    plugin_source = (ROOT / "perf_benchmark/plugins/normalization/cruxeval/__init__.py").read_text()
    assert "exec(" not in plugin_source
    assert "eval(" not in plugin_source
    assert "json.loads" not in plugin_source
    plugin = CRUXEvalNormalization(parse_cruxeval_settings(_CRUXEVAL))
    rows = _rows("cruxeval.jsonl")
    assert len(rows) >= 3
    output_draft = list(plugin.normalize_record(rows[0], 0))[0]
    assert output_draft.session_id == "cruxeval/test/sample_0"
    assert output_draft.turn_id == "cruxeval/test/sample_0:turn-1"
    assert output_draft.turn_order_key == 0
    assert "tools" not in output_draft.request
    prompt = output_draft.request["messages"][0]["content"]
    assert prompt.startswith("You are given a Python function")
    assert "Do not execute the code." in prompt
    assert rows[0]["code"] in prompt
    assert "assert f(1) == ??" in prompt
    assert "OUTPUT_SENTINEL_DO_NOT_SEND" not in prompt
    assert output_draft.recorded_response == {
        "role": "assistant",
        "content": "OUTPUT_SENTINEL_DO_NOT_SEND",
    }
    assert output_draft.metadata["license"] == "mit"
    assert output_draft.metadata["mode"] == "predict_output"
    trapped = list(plugin.normalize_record(rows[2], 2))[0]
    assert "EXECUTED" in trapped.request["messages"][0]["content"]
    assert trapped.recorded_response["content"] == "TRAP_OUTPUT"
    assert "TRAP_OUTPUT" not in trapped.request["messages"][0]["content"]
    predict_input = CRUXEvalNormalization(parse_cruxeval_settings({"mode": "predict_input"}))
    hidden = list(predict_input.normalize_record(rows[1], 4))[0]
    assert hidden.session_id == "cruxeval/test/sample_1"
    input_prompt = hidden.request["messages"][0]["content"]
    assert "assert f(??) == 'ok'" in input_prompt
    assert "INPUT_SENTINEL_HIDDEN" not in input_prompt
    assert hidden.recorded_response["content"] == "INPUT_SENTINEL_HIDDEN"
    assert hidden.metadata["mode"] == "predict_input"
    literal = {
        **rows[0],
        "id": "literal_0",
        "input": "{1: None}",
        "output": "[(4, 1)]",
    }
    embedded = list(plugin.normalize_record(literal, 8))[0]
    assert "assert f({1: None}) == ??" in embedded.request["messages"][0]["content"]
    assert embedded.recorded_response["content"] == "[(4, 1)]"
    assert embedded.session_id == "cruxeval/test/literal_0"
    hidden_literal = list(predict_input.normalize_record(literal, 9))[0]
    assert "assert f(??) == [(4, 1)]" in hidden_literal.request["messages"][0]["content"]
    assert "{1: None}" not in hidden_literal.request["messages"][0]["content"]
    assert hidden_literal.recorded_response["content"] == "{1: None}"
    capped = CRUXEvalNormalization(parse_cruxeval_settings({"max_rows": 1}))
    assert list(capped.normalize_record(rows[1], 1)) == []
    assert list(capped.normalize_record(rows[0], 0))[0].session_id == "cruxeval/test/sample_0"


def test_cruxeval_rejects_missing_fields() -> None:
    plugin = CRUXEvalNormalization(parse_cruxeval_settings({}))
    record = _rows("cruxeval.jsonl")[0]
    with pytest.raises(ValueError, match="code"):
        list(plugin.normalize_record({**record, "code": ""}, 0))
    with pytest.raises(ValueError, match="input"):
        list(plugin.normalize_record({**record, "input": ""}, 1))
    missing = dict(record)
    del missing["output"]
    with pytest.raises(ValueError, match="output"):
        list(plugin.normalize_record(missing, 2))
    with pytest.raises(ValueError, match="id"):
        list(plugin.normalize_record({**record, "id": ""}, 3))


async def _payload(ctx, row, name="request"):
    ctx.payloads.seal()
    ref = PayloadRef(row[f"{name}_payload_offset"], row[f"{name}_payload_bytes"])
    return json.loads(bytes(ctx.payloads.view(ref)))


@pytest.mark.parametrize(
    ("name", "filename", "parser", "plugin_type", "settings"),
    [
        ("frames", "frames.jsonl", parse_frames_settings, FramesNormalization, _FRAMES),
        ("longwriter", "longwriter.jsonl", parse_longwriter_settings, LongWriterNormalization, _LONGWRITER),
        ("helpsteer3", "helpsteer3.jsonl", parse_helpsteer_settings, HelpSteer3Normalization, _HELPSTEER),
        ("cruxeval", "cruxeval.jsonl", parse_cruxeval_settings, CRUXEvalNormalization, _CRUXEVAL),
    ],
)
async def test_jsonl_fixture_prepares_offline(
    name,
    filename,
    parser,
    plugin_type,
    settings,
    tmp_path,
    run_context,
    monkeypatch,
    tokenizer_path,
) -> None:
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    prepared = {**settings, "tokenizer_path": str(tokenizer_path)}
    parser(prepared)
    run = Run(name=name)
    ctx = run_context("loader", {}, run)
    loader = HFDatasetsLoader(parse_loader_settings({
        "dataset": "json",
        "data_files": [str(ROOT / "examples" / "data" / filename)],
        "split": "train",
        "cache_dir": str(tmp_path / name),
        "batch_rows": 8,
    }))
    plugin = create_registry().bind("normalization", name, prepared).plugin
    assert isinstance(plugin, plugin_type)
    source = await LoaderHost(loader, events=ctx.events).open(
        LoaderContext(ctx.base_dir, ctx.cancellation)
    )
    try:
        rows = []
        host = NormalizationHost(plugin, payloads=ctx.payloads, events=ctx.events)
        async for batch in host.transform(
            source, NormalizationContext(ctx.base_dir, ctx.cancellation)
        ):
            rows.extend(batch.to_pylist())
    finally:
        await source.close()
    assert len(rows) == 3
    assert rows[0]["input_kind"] == "chat"
    assert rows[0]["context_mode"] == "snapshot"
    assert rows[0]["turn_order_key"] == 0
    payload = await _payload(ctx, rows[0])
    if name == "frames":
        assert payload["messages"] == [{"role": "user", "content": "Who wrote the sentinel novel?"}]
        assert "tools" not in payload
        assert "ANSWER_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        assert "WIKI_SENTINEL_DO_NOT_FETCH" not in json.dumps(payload)
        recorded = await _payload(ctx, rows[0], "recorded_response")
        assert recorded == {"role": "assistant", "content": "ANSWER_SENTINEL_DO_NOT_SEND"}
    elif name == "longwriter":
        assert payload["messages"][0]["role"] == "user"
        assert all(message["role"] != "assistant" for message in payload["messages"])
        recorded = await _payload(ctx, rows[1], "recorded_response")
        assert "ASSISTANT_SENTINEL_DO_NOT_SEND" in recorded["content"]
        sent = await _payload(ctx, rows[1])
        assert "ASSISTANT_SENTINEL_DO_NOT_SEND" not in json.dumps(sent)
        assert sent["messages"][0]["content"] == "SYSTEM_SENTINEL"
    elif name == "helpsteer3":
        assert payload["messages"] == [{"role": "user", "content": "Name a primary color."}]
        assert "NEG_RECORDED blue" not in json.dumps(payload)
        assert "LOSER_RESPONSE2_DO_NOT_SEND" not in json.dumps(payload)
        assert rows[2]["session_id"] == "helpsteer3/preference/validation/3"
        assert "INDIVIDUAL_SENTINEL_DO_NOT_SEND" not in json.dumps(payload)
        assert "INDIVIDUAL_SENTINEL_DO_NOT_SEND" in rows[0]["metadata_json"]
        recorded = await _payload(ctx, rows[0], "recorded_response")
        assert recorded == {"role": "assistant", "content": "NEG_RECORDED blue"}
        history = await _payload(ctx, rows[1])
        assert history["messages"][2]["content"] == "HISTORY_ASSISTANT_STAYS"
        assert "POS_RECORDED two" not in json.dumps(history)
    else:
        assert payload["messages"][0]["role"] == "user"
        assert "tools" not in payload
        assert "def f(n):" in payload["messages"][0]["content"]
        assert "OUTPUT_SENTINEL_DO_NOT_SEND" not in payload["messages"][0]["content"]
        recorded = await _payload(ctx, rows[0], "recorded_response")
        assert recorded == {"role": "assistant", "content": "OUTPUT_SENTINEL_DO_NOT_SEND"}
        assert rows[0]["session_id"] == "cruxeval/test/sample_0"
