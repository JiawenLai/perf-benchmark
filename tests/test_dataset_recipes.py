from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp import web
from pydantic import ValidationError

from perf_benchmark.config import (
    DatasetConfig,
    DisabledWarmupPluginConfig,
    EffectiveConfig,
    ClosedLoopTrialsConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.application import run_benchmark
from perf_benchmark.application.components import build_component_graph
from perf_benchmark.core.models import ChatInput
from perf_benchmark.datasets.recipes import DATASET_RECIPES, MappedDatasetNormalizer
from perf_benchmark.datasets.io.readers import RawRecord
from perf_benchmark.datasets.preparation.routes import resolve_profile_binding


def _build_graph(config):
    binding = resolve_profile_binding(
        config.dataset.profile, config.dataset.profile_settings
    )
    return build_component_graph(
        config,
        profile_binding=binding,
        input_kind=binding.definition.capabilities.input_kinds[0],
    )


class CharacterCounter:
    name = "characters"
    version = "1"

    def count(self, text: str) -> int:
        return len(text)


@pytest.mark.parametrize(
    ("recipe", "row", "prompt", "answer"),
    [
        (
            "alpaca",
            {
                "id": "alpaca-1",
                "conversations": [
                    {"from": "human", "value": "Explain TCP"},
                    {"from": "gpt", "value": "A transport protocol"},
                ],
            },
            "Explain TCP",
            "A transport protocol",
        ),
        (
            "longalpaca",
            {"id": "long-1", "instruction": "Summarize", "input": "a document", "output": "summary"},
            "Summarize\na document",
            "summary",
        ),
        (
            "alpaca",
            {"id": "alpaca-swift", "conversation": [{"human": "Hello", "assistant": "Hi"}]},
            "Hello",
            "Hi",
        ),
        (
            "gsm8k",
            {"id": "gsm-1", "question": "What is 2+2?", "answer": "4"},
            "What is 2+2?\nPlease reason step by step, and put your final answer within \\boxed{}.",
            "4",
        ),
        (
            "humaneval",
            {
                "task_id": "HumanEval/0",
                "prompt": "def add(a, b):",
                "canonical_solution": " return a + b",
            },
            "Write a solution to the following problem and make sure that it passes the tests:\n"
            "```python\ndef add(a, b):\n```",
            " return a + b",
        ),
        (
            "mbpp",
            {"task_id": 0, "text": "Return the sum", "code": "return a + b"},
            "Return the sum",
            "return a + b",
        ),
        (
            "math500",
            {"id": "math-1", "problem": "Solve x=1", "solution": "x=1"},
            "Solve x=1\nPlease reason step by step, and put your final answer within \\boxed{}.",
            "x=1",
        ),
        (
            "openqa",
            {
                "id": "qa-1",
                "question": "Capital of France?",
                "chatgpt_answers": ["Paris"],
                "human_answers": ["Paris, France"],
            },
            "Capital of France?",
            "Paris",
        ),
        (
            "sharegpt-single",
            {
                "id": "share-1",
                "conversations": [
                    {"from": "human", "value": "Hello"},
                    {"from": "gpt", "value": "Hi"},
                    {"from": "human", "value": "Ignored"},
                ],
            },
            "Hello",
            "Hi",
        ),
    ],
)
def test_legacy_single_turn_recipes_share_one_normalizer(
    recipe: str, row: dict, prompt: str, answer: str
) -> None:
    normalized = MappedDatasetNormalizer(
        DATASET_RECIPES[recipe], token_counter=CharacterCounter()
    ).normalize(RawRecord(row, f"fixture:{recipe}"))

    assert normalized.source_request_id == str(row.get("id", row.get("task_id")))
    assert isinstance(normalized.input, ChatInput)
    assert normalized.input.messages[0].role == "user"
    assert normalized.input.messages[0].content == prompt
    assert normalized.expected_input_tokens == len(prompt)
    assert normalized.expected_output_tokens == len(answer)
    assert normalized.metadata["recipe"] == recipe


def test_cached_recipe_rows_preserve_precomputed_lengths() -> None:
    normalized = MappedDatasetNormalizer(DATASET_RECIPES["gsm8k"]).normalize(
        RawRecord(
            {
                "id": "cached-1",
                "prompt": "cached prompt",
                "input_len": 11,
                "output_len": 19,
            },
            "cache:1",
        )
    )

    assert normalized.input.messages[0].content == "cached prompt"
    assert normalized.expected_input_tokens == 11
    assert normalized.expected_output_tokens == 19


def test_mapped_recipe_rejects_invalid_rows_without_global_state() -> None:
    normalizer = MappedDatasetNormalizer(DATASET_RECIPES["openqa"])

    with pytest.raises(ValueError, match="question"):
        normalizer.normalize(RawRecord({"id": "bad"}, "bad:1"))


def test_recipe_adapter_is_canonical_and_legacy_recipe_fields_are_rejected(
    tmp_path: Path,
) -> None:
    dataset = DatasetConfig(
        path=tmp_path / "gsm.jsonl",
        work_dir=tmp_path / "work",
        profile="gsm8k",
    )
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://localhost", model="m"),
        dataset=dataset,
        trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
        results=ResultsConfig(database=tmp_path / "result.db"),
    )

    assert config.dataset.profile == "gsm8k"
    retired = DatasetConfig(
            path=tmp_path / "data.jsonl",
            work_dir=tmp_path / "work-2",
            profile="mapped-chat",
        )
    with pytest.raises(ValueError, match="unknown dataset profile"):
        _build_graph(
            config.model_copy(update={"dataset": retired})
        )
    with pytest.raises(ValidationError, match="recipe"):
        DatasetConfig(
            path=tmp_path / "data.jsonl",
            work_dir=tmp_path / "work-3",
            profile="openai-messages",
            recipe="gsm8k",
        )


@pytest.mark.parametrize(
    ("adapter", "recipe"),
    [
        ("costrict", None),
        ("mapped-chat", "code-review"),
        ("mapped-chat", "filtered"),
        ("mapped-chat", "jsonkv"),
        ("mapped-chat", "mediway"),
        ("mapped-chat", "sale-agent"),
        ("mapped-chat", "sznsh"),
    ],
)
def test_retired_internal_dataset_formats_are_rejected(
    tmp_path: Path, adapter: str, recipe: str | None
) -> None:
    dataset = DatasetConfig(
            path=tmp_path / "data.jsonl",
            work_dir=tmp_path / "work-retired",
            profile=adapter,
        )
    with pytest.raises(ValueError, match="unknown dataset profile"):
        _build_graph(
            EffectiveConfig(
                target=TargetConfig(base_url="http://localhost", model="m"),
                dataset=dataset,
                trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
                results=ResultsConfig(database=tmp_path / "result.db"),
            )
        )


@asynccontextmanager
async def _chat_server(bodies: list[dict]):
    async def handler(request: web.Request):
        bodies.append(await request.json())
        return web.json_response(
            {
                "choices": [{"message": {"content": "4"}}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 1},
            }
        )

    app = web.Application()
    app.router.add_post("/chat", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_raw_recipe_runs_through_application(
    tmp_path: Path, write_jsonl, monkeypatch
) -> None:
    class FakeConfiguredCounter:
        def __init__(
            self,
            path: str,
            *,
            trust_remote_code: bool,
            fingerprint: str,
            backend_version: str | None = None,
        ) -> None:
            self.name = f"fake:{path}"
            self.version = "1"

        def count(self, text: str) -> int:
            return len(text)

    monkeypatch.setattr(
        "perf_benchmark.datasets.builtin_plugins.TransformersTokenCounter",
        FakeConfiguredCounter,
    )
    monkeypatch.setattr(
        "perf_benchmark.application.tokenization.TransformersTokenCounter",
        FakeConfiguredCounter,
    )
    tokenizer_path = tmp_path / "tokenizer"
    tokenizer_path.mkdir()
    (tokenizer_path / "tokenizer.json").write_text("{}", encoding="utf-8")
    source = write_jsonl(
        "gsm8k.jsonl",
        [{"id": "gsm-1", "question": "What is 2+2?", "answer": "4"}],
    )
    bodies: list[dict] = []
    async with _chat_server(bodies) as base_url:
        result = await run_benchmark(
            EffectiveConfig(
                target=TargetConfig(
                    base_url=base_url,
                    model="m",
                    protocol={"kind": "openai-chat", "endpoint": "/chat", "stream": False},
                ),
                dataset=DatasetConfig(
                    path=source,
                    work_dir=tmp_path / "work-app",
                    profile="gsm8k",
                        tokenizer={
                            "path": tokenizer_path,
                        },
                ),
                trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
                warmup=DisabledWarmupPluginConfig(),
                results=ResultsConfig(database=tmp_path / "result-app.db", reporters=()),
            )
        )

    assert result.summary.total == result.summary.succeeded == 1
    assert bodies[0]["messages"] == [
        {
            "role": "user",
            "content": "What is 2+2?\nPlease reason step by step, and put your "
            "final answer within \\boxed{}.",
        }
    ]
    assert "max_tokens" not in bodies[0]
