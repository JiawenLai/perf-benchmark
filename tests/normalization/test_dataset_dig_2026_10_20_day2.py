from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
import pytest
import yaml

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import LoaderContext, NormalizationContext
from perf_benchmark.pipeline.contracts.normalization import TurnDraft
from perf_benchmark.pipeline.preparation.datasets import SOURCE_ORDER_COLUMN, LoaderHost
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.preparation.streaming import NormalizationHost
from perf_benchmark.plugins import create_registry
from perf_benchmark.plugins.loader.hf_datasets import HFDatasetsLoader
from perf_benchmark.plugins.loader.hf_datasets import parse_settings as parse_loader_settings
from perf_benchmark.plugins.normalization.arena_hard import (
    ArenaHardNormalization,
    parse_settings as parse_arena_hard_settings,
)
from perf_benchmark.plugins.normalization.bigcodebench import (
    BigCodeBenchNormalization,
    parse_settings as parse_bigcodebench_settings,
)
from perf_benchmark.plugins.normalization.hotpot_qa import (
    HotpotQANormalization,
    parse_settings as parse_hotpot_qa_settings,
)
from perf_benchmark.plugins.normalization.ifeval import (
    IFEvalNormalization,
    parse_settings as parse_ifeval_settings,
)
from perf_benchmark.plugins.normalization.math_500 import (
    MATH500Normalization,
    parse_settings as parse_math_500_settings,
)
from perf_benchmark.plugins.normalization.mbpp import (
    MBPPNormalization,
    parse_settings as parse_mbpp_settings,
)
from perf_benchmark.plugins.normalization.mmlu_pro import (
    MMLUProNormalization,
    parse_settings as parse_mmlu_pro_settings,
)
from perf_benchmark.plugins.normalization.wildbench import (
    WildBenchNormalization,
    parse_settings as parse_wildbench_settings,
)

ROOT = Path(__file__).resolve().parents[2]
_PLUGINS = (
    "ifeval",
    "math_500",
    "mbpp",
    "bigcodebench",
    "hotpot_qa",
    "arena_hard",
    "wildbench",
    "mmlu_pro",
)
_EXAMPLES = (
    "ifeval",
    "math-500",
    "mbpp",
    "bigcodebench",
    "hotpot-qa",
    "arena-hard",
    "wildbench",
    "mmlu-pro",
)
_PARSERS = {
    IFEvalNormalization: parse_ifeval_settings,
    MATH500Normalization: parse_math_500_settings,
    MBPPNormalization: parse_mbpp_settings,
    BigCodeBenchNormalization: parse_bigcodebench_settings,
    HotpotQANormalization: parse_hotpot_qa_settings,
    ArenaHardNormalization: parse_arena_hard_settings,
    WildBenchNormalization: parse_wildbench_settings,
    MMLUProNormalization: parse_mmlu_pro_settings,
}
_HOTPOT_SETTINGS = {"config": "distractor", "split": "validation", "max_context_chars": 8000}
_SENTINELS = {
    "ifeval": ("KWARGS_SENTINEL_DO_NOT_SEND", "punctuation:no_comma"),
    "math_500": ("SOLUTION_SENTINEL_DO_NOT_SEND", "(3, pi/2)"),
    "mbpp": ("CODE_SENTINEL_DO_NOT_SEND", "TEST_LIST_SENTINEL_DO_NOT_SEND"),
    "bigcodebench": (
        "COMPLETE_PROMPT_SENTINEL_DO_NOT_SEND",
        "SOLUTION_SENTINEL_DO_NOT_SEND",
        "CODE_PROMPT_SENTINEL_DO_NOT_SEND",
        "TEST_SENTINEL_DO_NOT_SEND",
    ),
    "hotpot_qa": ("ANSWER_SENTINEL_DO_NOT_SEND", "SUPPORTING_FACT_SENTINEL"),
    "arena_hard": ("SECOND_TURN_SENTINEL_DO_NOT_SEND",),
    "wildbench": (
        "REFERENCE_SENTINEL_DO_NOT_SEND",
        "CHECKLIST_SENTINEL_DO_NOT_SEND",
        "INTENT_SENTINEL_DO_NOT_SEND",
    ),
    "mmlu_pro": ("COT_SENTINEL_DO_NOT_SEND",),
}


def test_catalog_resolves_day2_plugins() -> None:
    registry = create_registry()
    for name in _PLUGINS:
        spec = registry.resolve("normalization", name)
        assert spec.stage == "normalization"
        assert spec.name == name


def test_example_configs_bind_day2_plugins() -> None:
    registry = create_registry()
    for name in _EXAMPLES:
        config = yaml.safe_load((ROOT / "examples" / f"{name}.yaml").read_text())
        bound = registry.bind_pipeline(config["pipeline"])
        assert bound["normalization"].name in _PLUGINS


class _Source:
    def __init__(self, records):
        self.records = records
        self.fingerprint = "dataset-dig-day2"

    @property
    def schema(self):
        return pa.Table.from_pylist(self.records).schema.append(
            pa.field(SOURCE_ORDER_COLUMN, pa.int64())
        )

    async def close(self):
        return None

    async def batches(self):
        table = pa.Table.from_pylist(self.records)
        orders = pa.array(range(len(self.records)), type=pa.int64())
        yield table.append_column(SOURCE_ORDER_COLUMN, orders).to_batches()[0]


async def _normalize(plugin_type, records, run_context, settings):
    run = Run(name="dataset-dig-day2")
    ctx = run_context("normalization", settings, run)
    plugin = plugin_type(_PARSERS[plugin_type](settings))
    host = NormalizationHost(plugin, payloads=ctx.payloads, events=ctx.events)
    rows = []
    context = NormalizationContext(ctx.base_dir, ctx.cancellation)
    async for batch in host.transform(_Source(records), context):
        rows.extend(batch.to_pylist())
    return rows, ctx


async def _payload(ctx, row):
    ctx.payloads.seal()
    ref = PayloadRef(row["request_payload_offset"], row["request_payload_bytes"])
    return json.loads(bytes(ctx.payloads.view(ref)))


def _assert_single_user_message(payload: dict) -> str:
    assert set(payload) == {"messages"}
    assert "tools" not in payload
    assert len(payload["messages"]) == 1
    message = payload["messages"][0]
    assert set(message) == {"role", "content"}
    assert message["role"] == "user"
    assert message["content"]
    return message["content"]


def test_ifeval_prompt_excludes_kwargs() -> None:
    plugin = IFEvalNormalization(parse_ifeval_settings({}))
    record = {
        "key": 1000,
        "prompt": "Write a summary without commas.",
        "instruction_id_list": ["punctuation:no_comma"],
        "kwargs": [{"prompt_to_repeat": "KWARGS_SENTINEL_DO_NOT_SEND"}],
    }
    drafts = list(plugin.normalize_record(record, 0))
    assert len(drafts) == 1
    draft = drafts[0]
    assert isinstance(draft, TurnDraft)
    assert draft.session_id == "ifeval-1000"
    assert draft.turn_id == "ifeval-1000:turn-1"
    assert draft.turn_order_key == 0
    content = _assert_single_user_message(draft.request)
    assert content == "Write a summary without commas."
    assert draft.reference_output_tokens is None
    assert "KWARGS_SENTINEL_DO_NOT_SEND" not in json.dumps(draft.request)
    assert "punctuation:no_comma" not in json.dumps(draft.metadata)
    with pytest.raises(ValueError, match="key"):
        list(plugin.normalize_record({**record, "key": True}, 1))


def test_math_500_uses_problem_and_keeps_solution_out() -> None:
    plugin = MATH500Normalization(parse_math_500_settings({}))
    record = {
        "problem": "Convert (0, 3) to polar coordinates.",
        "solution": "SOLUTION_SENTINEL_DO_NOT_SEND",
        "answer": "(3, pi/2)",
        "subject": "Precalculus",
        "level": 2,
        "unique_id": "test/precalculus/807.json",
    }
    draft = list(plugin.normalize_record(record, 0))[0]
    assert draft.session_id == "test/precalculus/807.json"
    assert draft.turn_id == "test/precalculus/807.json:turn-1"
    assert draft.turn_order_key == 0
    content = _assert_single_user_message(draft.request)
    assert content == (
        "Convert (0, 3) to polar coordinates.\n"
        "Please reason step by step, and put your final answer within \\boxed{}."
    )
    assert draft.reference_output_tokens.texts == ("(3, pi/2)",)
    assert draft.metadata["subject"] == "Precalculus"
    assert draft.metadata["level"] == 2
    assert "SOLUTION_SENTINEL_DO_NOT_SEND" not in json.dumps(draft.request)
    assert "SOLUTION_SENTINEL_DO_NOT_SEND" not in json.dumps(draft.metadata)


def test_mbpp_sanitized_prompt_excludes_tests_and_code() -> None:
    with pytest.raises(ValueError, match="sanitized"):
        parse_mbpp_settings({"config": "full"})
    plugin = MBPPNormalization(parse_mbpp_settings({"config": "sanitized"}))
    record = {
        "task_id": 11,
        "prompt": "Write a function to add two numbers.",
        "code": "CODE_SENTINEL_DO_NOT_SEND",
        "test_list": ["TEST_LIST_SENTINEL_DO_NOT_SEND"],
        "test_imports": ["import math"],
    }
    draft = list(plugin.normalize_record(record, 0))[0]
    assert draft.session_id == "mbpp-11"
    assert draft.turn_id == "mbpp-11:turn-1"
    assert draft.turn_order_key == 0
    content = _assert_single_user_message(draft.request)
    assert content == "Write a function to add two numbers."
    assert draft.reference_output_tokens.texts == ("CODE_SENTINEL_DO_NOT_SEND",)
    assert "TEST_LIST_SENTINEL_DO_NOT_SEND" not in json.dumps(draft.request)


def test_bigcodebench_pins_v014_and_uses_instruct_prompt() -> None:
    with pytest.raises(ValueError, match="v0.1.4"):
        parse_bigcodebench_settings({"split": "v0.1.3"})
    plugin = BigCodeBenchNormalization(parse_bigcodebench_settings({"split": "v0.1.4"}))
    record = {
        "task_id": "BigCodeBench/0",
        "instruct_prompt": "Calculate the average of absolute differences.",
        "complete_prompt": "COMPLETE_PROMPT_SENTINEL_DO_NOT_SEND",
        "canonical_solution": "SOLUTION_SENTINEL_DO_NOT_SEND",
        "code_prompt": "CODE_PROMPT_SENTINEL_DO_NOT_SEND",
        "test": "TEST_SENTINEL_DO_NOT_SEND",
    }
    draft = list(plugin.normalize_record(record, 0))[0]
    assert draft.session_id == "BigCodeBench/0"
    assert draft.turn_id == "BigCodeBench/0:turn-1"
    assert draft.turn_order_key == 0
    assert draft.metadata["split"] == "v0.1.4"
    content = _assert_single_user_message(draft.request)
    assert content == "Calculate the average of absolute differences."
    dumped = json.dumps(draft.request)
    assert "COMPLETE_PROMPT_SENTINEL_DO_NOT_SEND" not in dumped
    assert "SOLUTION_SENTINEL_DO_NOT_SEND" not in dumped
    assert "TEST_SENTINEL_DO_NOT_SEND" not in dumped


def test_hotpot_qa_truncates_context_and_keeps_the_question() -> None:
    with pytest.raises(ValueError, match="distractor"):
        parse_hotpot_qa_settings({**_HOTPOT_SETTINGS, "config": "fullwiki"})
    with pytest.raises(ValueError, match="validation"):
        parse_hotpot_qa_settings({**_HOTPOT_SETTINGS, "split": "train"})
    with pytest.raises(ValueError, match="max_context_chars"):
        parse_hotpot_qa_settings({**_HOTPOT_SETTINGS, "max_context_chars": 0})
    plugin = HotpotQANormalization(parse_hotpot_qa_settings({
        **_HOTPOT_SETTINGS,
        "max_context_chars": 4,
    }))
    record = {
        "id": "hp-1",
        "question": "Where was the author born?",
        "answer": "ANSWER_SENTINEL_DO_NOT_SEND",
        "type": "bridge",
        "level": "medium",
        "supporting_facts": [{"title": "SUPPORTING_FACT_SENTINEL", "sent_id": 0}],
        "context": [
            {"title": "Author", "sentences": ["Born in Paris."]},
            {"title": "Book", "sentences": ["Published later."]},
        ],
    }
    draft = list(plugin.normalize_record(record, 0))[0]
    assert draft.session_id == "hp-1"
    assert draft.turn_id == "hp-1:turn-1"
    assert draft.turn_order_key == 0
    assert draft.metadata["truncated"] is True
    assert draft.metadata["original_context_chars"] > 4
    content = _assert_single_user_message(draft.request)
    assert content == "Auth\n\nQuestion: Where was the author born?"
    assert draft.reference_output_tokens.texts == ("ANSWER_SENTINEL_DO_NOT_SEND",)
    dumped = json.dumps(draft.request)
    assert "ANSWER_SENTINEL_DO_NOT_SEND" not in dumped
    assert "SUPPORTING_FACT_SENTINEL" not in dumped
    assert "Published later." not in dumped


def test_arena_hard_uses_only_the_first_turn() -> None:
    plugin = ArenaHardNormalization(parse_arena_hard_settings({}))
    record = {
        "question_id": "328c149ed45a41c0b9d6f14659e63599",
        "category": "arena-hard-v0.1",
        "cluster": "ABC Sequence Puzzles & Groups",
        "turns": [
            {"content": "Use ABC notation to write a melody."},
            {"content": "SECOND_TURN_SENTINEL_DO_NOT_SEND"},
        ],
    }
    draft = list(plugin.normalize_record(record, 0))[0]
    assert draft.session_id == "328c149ed45a41c0b9d6f14659e63599"
    assert draft.turn_id == "328c149ed45a41c0b9d6f14659e63599:turn-1"
    assert draft.turn_order_key == 0
    content = _assert_single_user_message(draft.request)
    assert content == "Use ABC notation to write a melody."
    assert draft.metadata["category"] == "arena-hard-v0.1"
    with pytest.raises(ValueError, match="turns"):
        list(plugin.normalize_record({**record, "turns": []}, 1))


def test_wildbench_maps_messages_and_drops_toxic_or_redacted() -> None:
    with pytest.raises(ValueError, match="v2"):
        parse_wildbench_settings({"config": "v2-hard"})
    plugin = WildBenchNormalization(parse_wildbench_settings({"config": "v2"}))
    record = {
        "id": "ae006110bb364606",
        "conversation_input": [
            {"role": "user", "content": "Add ten governments.", "toxic": False, "redacted": None},
            {"role": "assistant", "content": "Which edition?", "toxic": False, "redacted": False},
        ],
        "references": {"gpt-4": "REFERENCE_SENTINEL_DO_NOT_SEND"},
        "checklist": ["CHECKLIST_SENTINEL_DO_NOT_SEND"],
        "intent": "INTENT_SENTINEL_DO_NOT_SEND",
        "primary_tag": "Editing",
    }
    draft = list(plugin.normalize_record(record, 0))[0]
    assert isinstance(draft, TurnDraft)
    assert draft.session_id == "ae006110bb364606"
    assert draft.turn_id == "ae006110bb364606:turn-1"
    assert draft.turn_order_key == 0
    assert draft.request == {"messages": [
        {"role": "user", "content": "Add ten governments."},
        {"role": "assistant", "content": "Which edition?"},
    ]}
    assert set(draft.request) == {"messages"}
    assert "tools" not in draft.request
    assert draft.reference_output_tokens.texts == ("REFERENCE_SENTINEL_DO_NOT_SEND",)
    assert draft.metadata["primary_tag"] == "Editing"
    dumped = json.dumps(draft.request)
    assert "CHECKLIST_SENTINEL_DO_NOT_SEND" not in dumped
    assert "INTENT_SENTINEL_DO_NOT_SEND" not in dumped
    assert "REFERENCE_SENTINEL_DO_NOT_SEND" not in dumped
    toxic = {
        **record,
        "conversation_input": [
            {"role": "user", "content": "TOXIC_BODY", "toxic": True, "redacted": False},
        ],
    }
    redacted = {
        **record,
        "conversation_input": [
            {"role": "user", "content": "REDACTED_BODY", "toxic": False, "redacted": True},
        ],
    }
    assert list(plugin.normalize_record(toxic, 1)) == []
    assert list(plugin.normalize_record(redacted, 2)) == []
    with pytest.raises(ValueError, match="role"):
        list(plugin.normalize_record({
            **record,
            "conversation_input": [{"role": "tool", "content": "no", "toxic": False}],
        }, 3))


def test_mmlu_pro_renders_options_without_cot() -> None:
    with pytest.raises(ValueError, match="test"):
        parse_mmlu_pro_settings({"split": "validation"})
    plugin = MMLUProNormalization(parse_mmlu_pro_settings({"split": "test"}))
    record = {
        "question_id": 1,
        "question": "What is 2 + 2?",
        "options": ["3", "4", "5", "6"],
        "answer": "B",
        "answer_index": 1,
        "cot_content": "COT_SENTINEL_DO_NOT_SEND",
        "category": "math",
        "src": "fixture",
    }
    draft = list(plugin.normalize_record(record, 0))[0]
    assert draft.session_id == "mmlu_pro-1"
    assert draft.turn_id == "mmlu_pro-1:turn-1"
    assert draft.turn_order_key == 0
    content = _assert_single_user_message(draft.request)
    assert content == "What is 2 + 2?\nA. 3\nB. 4\nC. 5\nD. 6\nAnswer with the letter only."
    assert draft.reference_output_tokens.texts == ("B",)
    assert draft.metadata["category"] == "math"
    assert "COT_SENTINEL_DO_NOT_SEND" not in json.dumps(draft.request)
    with pytest.raises(ValueError, match="answer"):
        list(plugin.normalize_record({**record, "answer": "E"}, 1))


async def test_wildbench_prepare_skips_toxic_rows(run_context) -> None:
    clean = {
        "id": "keep",
        "conversation_input": [{"role": "user", "content": "Keep this.", "toxic": False}],
        "primary_tag": "Editing",
        "input_tokens": 8,
    }
    toxic = {
        "id": "drop",
        "conversation_input": [{"role": "user", "content": "TOXIC_BODY", "toxic": True}],
    }
    rows, ctx = await _normalize(
        WildBenchNormalization,
        [clean, toxic],
        run_context,
        {"config": "v2"},
    )
    assert len(rows) == 1
    assert rows[0]["session_id"] == "keep"
    assert rows[0]["turn_order_key"] == 0
    payload = await _payload(ctx, rows[0])
    assert payload == {"messages": [{"role": "user", "content": "Keep this."}]}
    assert "TOXIC_BODY" not in json.dumps(payload)


@pytest.mark.parametrize(
    ("name", "filename", "settings", "session_id"),
    [
        ("ifeval", "ifeval.jsonl", {}, "ifeval-1000"),
        ("math_500", "math-500.jsonl", {}, "test/precalculus/807.json"),
        ("mbpp", "mbpp.jsonl", {"config": "sanitized"}, "mbpp-11"),
        ("bigcodebench", "bigcodebench.jsonl", {"split": "v0.1.4"}, "BigCodeBench/0"),
        (
            "hotpot_qa",
            "hotpot-qa.jsonl",
            {"config": "distractor", "split": "validation", "max_context_chars": 8000},
            "hp-1",
        ),
        ("arena_hard", "arena-hard.jsonl", {}, "328c149ed45a41c0b9d6f14659e63599"),
        ("wildbench", "wildbench.jsonl", {"config": "v2"}, "ae006110bb364606"),
        ("mmlu_pro", "mmlu-pro.jsonl", {"split": "test"}, "mmlu_pro-1"),
    ],
)
async def test_jsonl_fixture_prepares_one_turn(
    name,
    filename,
    settings,
    session_id,
    tmp_path,
    run_context,
    monkeypatch,
) -> None:
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    run = Run(name=name)
    ctx = run_context("loader", {}, run)
    loader = HFDatasetsLoader(parse_loader_settings({
        "dataset": "json",
        "data_files": [str(ROOT / "examples" / "data" / filename)],
        "split": "train",
        "cache_dir": str(tmp_path / name),
        "batch_rows": 8,
    }))
    plugin = create_registry().bind("normalization", name, settings).plugin
    source = await LoaderHost(loader, events=ctx.events).open(
        LoaderContext(ctx.base_dir, ctx.cancellation)
    )
    try:
        rows = []
        host = NormalizationHost(plugin, payloads=ctx.payloads, events=ctx.events)
        async for batch in host.transform(
            source,
            NormalizationContext(ctx.base_dir, ctx.cancellation),
        ):
            rows.extend(batch.to_pylist())
    finally:
        await source.close()
    assert len(rows) == 1
    assert rows[0]["session_id"] == session_id
    assert rows[0]["turn_id"] == f"{session_id}:turn-1"
    assert rows[0]["turn_order_key"] == 0
    assert rows[0]["input_kind"] == "chat"
    assert rows[0]["context_mode"] == "snapshot"
    payload = await _payload(ctx, rows[0])
    content = _assert_single_user_message(payload)
    blob = json.dumps(payload)
    for sentinel in _SENTINELS[name]:
        assert sentinel not in blob
    if name == "hotpot_qa":
        assert content.startswith("Author\nThe author was born in Paris")
        assert content.endswith("\n\nQuestion: Where was the author born?")
    if name == "mmlu_pro":
        assert "A. 3\nB. 4\nC. 5\nD. 6\nAnswer with the letter only." in content
    if name == "math_500":
        assert content.endswith("within \\boxed{}.")
