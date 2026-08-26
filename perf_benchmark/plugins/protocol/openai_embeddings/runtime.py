"""Protocol Plugin runtime for OpenAI embedding requests."""

from dataclasses import dataclass

from perf_benchmark.core.models import EmbeddingInput
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.plugins.protocol.common.chat_runtime import OpenAIChatClient, OpenAIChatTarget
from perf_benchmark.plugins.protocol.common.vector_runtime import VectorDecoder
from perf_benchmark.protocols.http import HttpRequest, json_request


@dataclass(frozen=True, slots=True)
class OpenAIEmbeddingTarget(OpenAIChatTarget):
    endpoint: str = "/v1/embeddings"
    stream: bool = False


class OpenAIEmbeddingEncoder:
    def encode(self, spec: RequestSpec, target: OpenAIEmbeddingTarget) -> HttpRequest:
        if not isinstance(spec.input, EmbeddingInput):
            raise TypeError("OpenAI embeddings require EmbeddingInput")
        return json_request(
            target,
            {
                "model": target.model,
                "input": list(spec.input.texts),
                "truncate_prompt_tokens": -1,
            },
            {"model", "input", "truncate_prompt_tokens"},
        )


class OpenAIEmbeddingClient(OpenAIChatClient):
    encoder_type = OpenAIEmbeddingEncoder
    decoder_type = VectorDecoder
