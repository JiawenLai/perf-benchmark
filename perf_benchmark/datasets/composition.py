from __future__ import annotations

from perf_benchmark.datasets.builders import ConversationTraceBuilder, IndependentRequestBuilder
from perf_benchmark.datasets.conversation_recipes import ConversationTurnNormalizer, ConversationTurnReader
from perf_benchmark.datasets.costrict import CostrictNormalizer
from perf_benchmark.datasets.mapped import DATASET_RECIPES, MappedDatasetNormalizer
from perf_benchmark.datasets.openai_audio import OpenAIAudioNormalizer
from perf_benchmark.datasets.openai_completions import OpenAICompletionsNormalizer, TimeReplayNormalizer
from perf_benchmark.datasets.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.openai_vectors import OpenAIEmbeddingsNormalizer, OpenAIRerankNormalizer
from perf_benchmark.datasets.policies import FixedOutputTokenPolicy
from perf_benchmark.datasets.readers import (
    ArrowReader, CsvReader, DirectoryReader, HuggingFaceReader, JsonArrayReader,
    JsonlReader, JsonObjectArrayReader, JsonObjectReader, ParquetReader,
    SyntheticTokenReader, XlsxReader,
)
from perf_benchmark.datasets.tokenizers import HuggingFaceTokenCounter
def build_dataset_builder(config):
    if config.builder == "independent":
        return IndependentRequestBuilder(
            batch_rows=config.ingest_batch_rows,
            batch_bytes=config.ingest_batch_bytes,
        )
    return ConversationTraceBuilder(
        allow_user_key_fallback=config.allow_user_key_fallback, idle_gap_seconds=config.idle_gap_seconds,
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
        if config.fixed_output_tokens is not None else normalizer
    )
def build_reader(format: str, *, batch_rows: int):
    if format in {"parquet", "arrow", "directory"}:
        readers = {"parquet": ParquetReader, "arrow": ArrowReader, "directory": DirectoryReader}
        return readers[format](batch_rows=batch_rows)
    if format == "huggingface":
        return HuggingFaceReader()
    if format == "synthetic-token":
        return SyntheticTokenReader()
    return {
        "jsonl": JsonlReader, "json-array": JsonArrayReader, "json-object": JsonObjectReader,
        "json-object-arrays": JsonObjectArrayReader, "csv": CsvReader, "xlsx": XlsxReader,
    }[format]()
def build_dataset_reader(dataset, workload):
    reader = build_reader(dataset.format, batch_rows=dataset.ingest_batch_rows)
    if dataset.adapter != "conversation-recipe":
        return reader
    context = getattr(workload, "context", None)
    return ConversationTurnReader(
        reader, recipe=dataset.recipe,
        context_mode=(
            "append-actual" if context is not None and context.kind == "append-actual-output" else "recorded"
        ),
        shared_prefix=dataset.shared_prefix,
    )
def _token_counter(config):
    if config.tokenizer is None:
        return None
    return HuggingFaceTokenCounter(config.tokenizer.model, trust_remote_code=config.tokenizer.trust_remote_code)
