from __future__ import annotations

from types import MappingProxyType

from perf_benchmark.datasets.pipeline.builders import (
    ConversationTraceBuilder,
    IndependentRequestBuilder,
)
from perf_benchmark.datasets.recipes.conversation import (
    ConversationContext,
    ConversationTurnNormalizer,
    ConversationTurnReader,
)
from perf_benchmark.datasets.adapters.costrict import CostrictNormalizer
from perf_benchmark.datasets.recipes import DATASET_RECIPES, MappedDatasetNormalizer
from perf_benchmark.datasets.adapters.openai_audio import OpenAIAudioNormalizer
from perf_benchmark.datasets.adapters.openai_completions import (
    OpenAICompletionsNormalizer,
    TimeReplayNormalizer,
)
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.adapters.openai_vectors import (
    OpenAIEmbeddingsNormalizer,
    OpenAIRerankNormalizer,
)
from perf_benchmark.datasets.pipeline.policies import FixedOutputTokenPolicy
from perf_benchmark.datasets.io.readers import (
    ArrowReader,
    CsvReader,
    DirectoryReader,
    HuggingFaceReader,
    JsonArrayReader,
    JsonlReader,
    JsonObjectArrayReader,
    JsonObjectReader,
    ParquetReader,
    SyntheticTokenReader,
    XlsxReader,
)
from perf_benchmark.datasets.tokenization.counter import TransformersTokenCounter

_READERS = MappingProxyType(
    {
        "parquet": (ParquetReader, True),
        "arrow": (ArrowReader, True),
        "directory": (DirectoryReader, True),
        "huggingface": (HuggingFaceReader, False),
        "synthetic-token": (SyntheticTokenReader, False),
        "jsonl": (JsonlReader, False),
        "json-array": (JsonArrayReader, False),
        "json-object": (JsonObjectReader, False),
        "json-object-arrays": (JsonObjectArrayReader, False),
        "csv": (CsvReader, False),
        "xlsx": (XlsxReader, False),
    }
)


def build_dataset_builder(config):
    if config.builder == "independent":
        return IndependentRequestBuilder(
            batch_rows=config.ingest_batch_rows,
            batch_bytes=config.ingest_batch_bytes,
        )
    return ConversationTraceBuilder(
        allow_user_key_fallback=config.allow_user_key_fallback,
        idle_gap_seconds=config.idle_gap_seconds,
    )


def build_normalizer(config):
    if config.adapter in {"conversation-recipe", "mapped-chat"}:
        counter = _token_counter(config)
        normalizer = (
            ConversationTurnNormalizer(config.recipe, token_counter=counter)
            if config.adapter == "conversation-recipe"
            else MappedDatasetNormalizer(DATASET_RECIPES[config.recipe], token_counter=counter)
        )
    else:
        normalizer = {
            "openai-messages": OpenAIMessagesNormalizer,
            "openai-completions": OpenAICompletionsNormalizer,
            "openai-embeddings": OpenAIEmbeddingsNormalizer,
            "openai-rerank": OpenAIRerankNormalizer,
            "openai-audio": OpenAIAudioNormalizer,
            "time-replay": TimeReplayNormalizer,
            "costrict": CostrictNormalizer,
        }[config.adapter]()
    return (
        FixedOutputTokenPolicy(normalizer, config.fixed_output_tokens)
        if config.fixed_output_tokens is not None
        else normalizer
    )


def build_reader(format: str, *, batch_rows: int):
    factory, batched = _READERS[format]
    return factory(batch_rows=batch_rows) if batched else factory()


def build_dataset_reader(dataset, workload):
    if dataset.format == "synthetic-token" and dataset.tokenizer is not None:
        path = getattr(dataset.tokenizer, "path", None)
        if path is None:
            raise ValueError("auto tokenizer must be resolved before synthetic generation")
        reader = SyntheticTokenReader(
            tokenizer_path=path,
            trust_remote_code=dataset.tokenizer.trust_remote_code,
            tokenizer_fingerprint=dataset.tokenizer.fingerprint,
        )
    else:
        reader = build_reader(dataset.format, batch_rows=dataset.ingest_batch_rows)
    if dataset.adapter != "conversation-recipe":
        return reader
    context = getattr(workload, "context", None)
    return ConversationTurnReader(
        reader,
        recipe=dataset.recipe,
        context_mode=(
            ConversationContext.APPEND_ACTUAL
            if context is not None and context.kind == "append-actual-output"
            else ConversationContext.RECORDED
        ),
        shared_prefix=dataset.shared_prefix,
    )


def _token_counter(config):
    if config.tokenizer is None:
        return None
    path = getattr(config.tokenizer, "path", None)
    if path is None:
        raise ValueError("auto tokenizer must be resolved before dataset preparation")
    return TransformersTokenCounter(
        str(path),
        trust_remote_code=config.tokenizer.trust_remote_code,
        fingerprint=config.tokenizer.fingerprint,
    )
