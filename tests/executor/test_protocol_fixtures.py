"""Protocol verification fixtures for Responses reasoning and Rerank usage."""
import json
from pathlib import Path

from perf_benchmark.app.config import load_config
from perf_benchmark.pipeline.contracts.normalization import TokenTexts
from perf_benchmark.plugins import create_registry

ROOT = Path(__file__).resolve().parents[2] / "examples" / "protocol"

# Mirrors perf_benchmark/plugins/executor/openai_responses/rust/src/decoder.rs.
RESPONSES_EVENT_TYPES = frozenset({
    "response.output_text.delta",
    "response.completed",
    "response.failed",
    "response.incomplete",
    "response.function_call_arguments.delta",
    "response.created",
    "response.queued",
    "response.in_progress",
    "response.output_item.added",
    "response.output_item.done",
    "response.content_part.added",
    "response.content_part.done",
    "response.output_text.done",
    "response.function_call_arguments.done",
    "response.refusal.delta",
    "response.refusal.done",
    "response.reasoning_part.added",
    "response.reasoning_part.done",
    "response.reasoning_summary_part.added",
    "response.reasoning_summary_part.done",
    "response.reasoning_summary_text.delta",
    "response.reasoning_summary_text.done",
    "response.reasoning_text.delta",
    "response.reasoning_text.done",
})

STREAM_ORDER = (
    "response.created",
    "response.in_progress",
    "response.output_item.added",
    "response.reasoning_part.added",
    "response.reasoning_text.delta",
    "response.reasoning_text.delta",
    "response.reasoning_text.done",
    "response.reasoning_part.done",
    "response.output_item.done",
    "response.output_item.added",
    "response.content_part.added",
    "response.output_text.delta",
    "response.output_text.delta",
    "response.output_text.done",
    "response.content_part.done",
    "response.output_item.done",
    "response.completed",
)


def _rows(name: str) -> list[dict]:
    path = ROOT / "data" / name
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _sample(name: str):
    return json.loads((ROOT / "samples" / name).read_text(encoding="utf-8"))


def test_protocol_configs_bind_existing_stages():
    registry = create_registry()
    expected = {
        "responses-reasoning.yaml": ("openai-responses", True, "data/responses-reasoning.jsonl"),
        "responses-reasoning-nonstream.yaml": ("openai-responses", False, "data/responses-reasoning.jsonl"),
        "rerank-usage.yaml": ("rerank", None, "data/rerank-random.jsonl"),
    }
    for filename, (executor, stream, data_file) in expected.items():
        config, base = load_config(ROOT / filename)
        assert (base / data_file).is_file()
        bound = registry.bind_pipeline(config["pipeline"])
        settings = bound["executor"].settings
        assert bound["executor"].spec.name == executor
        assert "include_reasoning" not in settings["extra_body"]
        if stream is None:
            assert "stream" not in settings
        else:
            assert settings["stream"] is stream
        drafts = []
        for index, record in enumerate(_rows(Path(data_file).name)):
            drafts.extend(bound["normalization"].plugin.normalize_record(record, index))
        assert len(drafts) == len(_rows(Path(data_file).name))
        assert all(draft.input_kind == ("responses" if executor == "openai-responses" else "rerank") for draft in drafts)


def test_responses_reasoning_sample_shapes():
    requests = _rows("responses-reasoning.jsonl")
    assert [row["id"] for row in requests] == ["reasoning-1", "reasoning-2"]
    assert all(isinstance(row["input"], str) and row["input"] for row in requests)
    assert all(set(row) == {"id", "input"} for row in requests)

    events = _sample("responses-reasoning-stream.json")
    assert [event["type"] for event in events] == list(STREAM_ORDER)
    assert all(event["type"] in RESPONSES_EVENT_TYPES for event in events)
    reasoning = [event["delta"] for event in events if event["type"] == "response.reasoning_text.delta"]
    generated = [event["delta"] for event in events if event["type"] == "response.output_text.delta"]
    assert "".join(reasoning) == "Let me think."
    assert "".join(generated) == "42"
    terminal = events[-1]
    assert terminal["type"] == "response.completed"
    assert terminal["response"]["status"] == "completed"
    body = _sample("responses-reasoning-nonstream.json")
    assert body["status"] == "completed"
    assert body["output"] == terminal["response"]["output"]
    assert body["usage"] == terminal["response"]["usage"] == {
        "input_tokens": 11,
        "output_tokens": 8,
        "total_tokens": 19,
        "input_tokens_details": {"cached_tokens": 0},
    }
    assert body["output"][0]["type"] == "reasoning"
    assert body["output"][1]["content"][0] == {"type": "output_text", "text": "42"}


def test_rerank_usage_sample_matches_random_row():
    rows = _rows("rerank-random.jsonl")
    paired = rows[0]
    assert paired["id"] == "rerank-1"
    assert isinstance(paired["query"], str) and paired["query"]
    assert all(isinstance(item, str) and item for item in paired["documents"])
    sample = _sample("rerank-usage.json")
    assert set(sample["usage"]) == {"prompt_tokens", "total_tokens"}
    assert all(type(sample["usage"][key]) is int and sample["usage"][key] >= 0 for key in sample["usage"])
    assert len(sample["results"]) == len(paired["documents"])
    indexes = [row["index"] for row in sample["results"]]
    scores = [row["relevance_score"] for row in sample["results"]]
    assert len(indexes) == len(set(indexes))
    assert set(indexes) <= set(range(len(paired["documents"])))
    assert scores == sorted(scores, reverse=True)
    assert all(isinstance(score, float) for score in scores)


def test_normalization_preserves_request_fields():
    registry = create_registry()
    responses = registry.bind_pipeline(load_config(ROOT / "responses-reasoning.yaml")[0]["pipeline"])
    draft = next(responses["normalization"].plugin.normalize_record(_rows("responses-reasoning.jsonl")[0], 0))
    assert draft.request == {"input": "What is 15 * 37? Answer with the number only."}
    assert isinstance(draft.estimated_input_tokens, TokenTexts)

    rerank = registry.bind_pipeline(load_config(ROOT / "rerank-usage.yaml")[0]["pipeline"])
    draft = next(rerank["normalization"].plugin.normalize_record(_rows("rerank-random.jsonl")[0], 0))
    assert draft.request["query"] == "Where are request measurements stored?"
    assert draft.request["documents"] == _rows("rerank-random.jsonl")[0]["documents"]
    assert draft.profile is not None and draft.profile.input_items == 3
    assert isinstance(draft.estimated_input_tokens, TokenTexts)
    assert len(draft.estimated_input_tokens.texts) == 4
