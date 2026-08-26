from pathlib import Path

from support import configured_effective_config

import pytest
from pydantic import ValidationError

from perf_benchmark.application.components import build_plugin_graph
from perf_benchmark.config.benchmark_definition import compile_mapping
from perf_benchmark.config.models import (
    ClosedLoopTrialsConfig,
    DatasetConfig,
    ResponseCancellationConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.scheduling.distributions import IntegerDistributionConfig
from perf_benchmark.core.runtime import (
    ResponseCompleted,
    TextDelta,
    ToolCallDelta,
    UsageReceived,
    is_output_chunk,
)
from perf_benchmark.plugins.protocol.openai_chat.runtime import OpenAIChatDecoder
from perf_benchmark.plugins.protocol.openai_responses.runtime import OpenAIResponsesDecoder
from perf_benchmark.protocols.http import HttpResponseChunk
from perf_benchmark.scheduling.distributions import compile_distribution
from perf_benchmark.scheduling.randomness import keyed_rng


def _config(tmp_path: Path, *, protocol: str, stream: bool, cancel):
    source = tmp_path / "requests.jsonl"
    source.touch()
    return configured_effective_config(
        target=TargetConfig(
            base_url="http://localhost",
            protocol={"kind": protocol, "stream": stream},
        ),
        dataset=DatasetConfig(path=source, profile="openai-messages", work_dir=tmp_path / "work"),
        trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
        cancel=cancel,
        results=ResultsConfig(database=tmp_path / "results.db"),
    )


def _graph(config):
    from perf_benchmark.datasets.preparation.routes import resolve_profile_binding

    binding = resolve_profile_binding(config.dataset.profile, config.dataset.profile_settings)
    return build_plugin_graph(
        config,
        profile_binding=binding,
        input_kind=binding.definition.capabilities.input_kinds[0],
    )


def test_empty_cancel_is_rejected_and_omission_disables_policy():
    with pytest.raises(ValidationError, match="cancel requires at least one"):
        ResponseCancellationConfig.model_validate({})
    assert (
        ResponseCancellationConfig.model_validate(
            {"time": {"distribution": "constant", "value": "1s"}}
        ).chunk
        is None
    )


@pytest.mark.parametrize("field", ("mode", "enabled", "probability"))
def test_cancel_has_one_distribution_contract_without_legacy_switches(field: str):
    with pytest.raises(ValidationError):
        ResponseCancellationConfig.model_validate(
            {"time": {"distribution": "constant", "value": "1s"}, field: True}
        )


def test_cancellation_distribution_sampling_is_keyed_and_bounded():
    distribution = compile_distribution(
        IntegerDistributionConfig.model_validate(
            {
            "distribution": "uniform",
            "min": 2,
            "max": 4,
            }
        ),
        integer=True,
    )
    first = distribution.sample(keyed_rng(2024, "trial", "logical", "attempt"))
    second = distribution.sample(keyed_rng(2024, "trial", "logical", "attempt"))
    assert first == second
    assert 2 <= first <= 4


def test_plugin_activation_normalizes_cancel_into_effective_config(tmp_path: Path):
    data = {
        "benchmark": {"fact_store": {"database": str(tmp_path / "facts.sqlite")}},
        "activations": [
            {
                "name": "dataset",
                "plugin": "builtin/jsonl-dataset",
                "config": {"path": str(tmp_path / "data.jsonl"), "profile": "openai-messages"},
            },
            {"name": "selection", "plugin": "builtin/selection"},
            {
                "name": "workload",
                "plugin": "builtin/fixed-concurrency",
                "config": {
                    "concurrency": 1,
                    "measured_candidates_count": 1,
                    "cancel": {
                        "chunk": {"distribution": "constant", "value": 2},
                        "time": {"distribution": "constant", "value": "500ms"},
                    },
                },
            },
            {
                "name": "target",
                "plugin": "builtin/openai-chat",
                "config": {"base_url": "http://localhost", "stream": True},
            },
        ],
    }
    config = compile_mapping(data)
    assert config.cancel is not None
    assert config.cancel.chunk.value == 2
    assert config.cancel.time.value == 500_000_000


def test_non_streaming_chunk_cancel_fails_preflight(tmp_path: Path):
    policy = ResponseCancellationConfig.model_validate(
        {"chunk": {"distribution": "constant", "value": 1}}
    )
    with pytest.raises(ValueError, match="non-streaming requests support cancel.time only"):
        _graph(_config(tmp_path, protocol="openai-chat", stream=False, cancel=policy))


def test_non_streaming_time_cancel_is_accepted(tmp_path: Path):
    policy = ResponseCancellationConfig.model_validate(
        {"time": {"distribution": "constant", "value": "1s"}}
    )
    _graph(_config(tmp_path, protocol="openai-chat", stream=False, cancel=policy))


def test_output_chunk_predicate_excludes_control_and_empty_events():
    assert is_output_chunk(TextDelta("text", 1))
    assert is_output_chunk(ToolCallDelta(0, "", "{", 2))
    assert not is_output_chunk(TextDelta("", 3))
    assert not is_output_chunk(ToolCallDelta(0, "", "", 4))
    assert not is_output_chunk(UsageReceived(1, 1, 0, 5))
    assert not is_output_chunk(ResponseCompleted(6))


def test_protocol_decoders_do_not_emit_empty_output_chunks():
    responses = OpenAIResponsesDecoder(stream=True)
    assert (
        responses.feed(
            HttpResponseChunk(b'event: response.output_text.delta\ndata: {"delta":""}\n\n', 1)
        )
        == []
    )
    chat = OpenAIChatDecoder(stream=True)
    events = chat.feed(
        HttpResponseChunk(
            b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{}}]}}]}\n\n', 1
        )
    )
    assert events == []
