"""Protocol Plugin runtime for OpenAI rerank requests."""

from dataclasses import dataclass

from perf_benchmark.core.models import RerankInput
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.plugins.protocol.common.chat_runtime import OpenAIChatClient, OpenAIChatTarget
from perf_benchmark.plugins.protocol.common.vector_runtime import VectorDecoder
from perf_benchmark.protocols.http import HttpRequest, json_request


@dataclass(frozen=True, slots=True)
class OpenAIRerankTarget(OpenAIChatTarget):
    endpoint: str = "/v1/rerank"
    stream: bool = False


class OpenAIRerankEncoder:
    def encode(self, spec: RequestSpec, target: OpenAIRerankTarget) -> HttpRequest:
        if not isinstance(spec.input, RerankInput):
            raise TypeError("OpenAI rerank requires RerankInput")
        return json_request(
            target,
            {
                "model": target.model,
                "query": spec.input.query,
                "documents": list(spec.input.documents),
                "truncate_prompt_tokens": -1,
            },
            {"model", "query", "documents", "truncate_prompt_tokens"},
        )


class OpenAIRerankClient(OpenAIChatClient):
    encoder_type = OpenAIRerankEncoder
    decoder_type = VectorDecoder
