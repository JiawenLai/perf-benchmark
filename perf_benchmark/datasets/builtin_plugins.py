from __future__ import annotations

from perf_benchmark.datasets.adapters.openai_audio import OpenAIAudioNormalizer
from perf_benchmark.datasets.adapters.openai_completions import (
    OpenAICompletionsNormalizer,
)
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.adapters.production_trace import ProductionTraceNormalizer
from perf_benchmark.datasets.adapters.openai_vectors import (
    OpenAIEmbeddingsNormalizer,
    OpenAIRerankNormalizer,
)
from perf_benchmark.datasets.io.readers import (
    ArrowReader,
    CsvReader,
    DirectoryReader,
    HuggingFaceReader,
    JsonArrayReader,
    JsonDocumentReader,
    JsonlReader,
    ParquetReader,
    XlsxReader,
)
from perf_benchmark.datasets.io.production_trace import ProductionTraceReader
from perf_benchmark.datasets.io.synthetic_reader import SyntheticTokenReader
from perf_benchmark.datasets.plugins import (
    AdapterComponents,
    TRANSFORMS,
    adapter_plugin,
    builder_plugin,
    reader_plugin,
)
from perf_benchmark.datasets.pipeline.builders import (
    ConversationTraceBuilder,
    IndependentRequestBuilder,
)
from perf_benchmark.datasets.pipeline.policies import FixedOutputTokenTransform
from perf_benchmark.datasets.recipes import DATASET_RECIPES, MappedDatasetNormalizer
from perf_benchmark.datasets.recipes.conversation import (
    ConversationContext,
    ConversationTurnNormalizer,
    ConversationTurnReader,
)
from perf_benchmark.datasets.tokenization.counter import TransformersTokenCounter


reader_plugin("json", version=JsonDocumentReader.version)(lambda _dataset: JsonDocumentReader())
reader_plugin("jsonl", version=JsonlReader.version)(lambda _dataset: JsonlReader())
reader_plugin("json-array", version=JsonArrayReader.version)(lambda _dataset: JsonArrayReader())


@reader_plugin("directory", version=DirectoryReader.version)
def build_directory_reader(dataset):
    return DirectoryReader(batch_rows=dataset.ingest_batch_rows)


reader_plugin("csv", version=CsvReader.version)(lambda _dataset: CsvReader())
reader_plugin("xlsx", version=XlsxReader.version)(lambda _dataset: XlsxReader())


@reader_plugin("parquet", version=ParquetReader.version)
def build_parquet_reader(dataset):
    return ParquetReader(batch_rows=dataset.ingest_batch_rows)


@reader_plugin("arrow", version=ArrowReader.version)
def build_arrow_reader(dataset):
    return ArrowReader(batch_rows=dataset.ingest_batch_rows)


reader_plugin("huggingface", version=HuggingFaceReader.version)(lambda _dataset: HuggingFaceReader())
reader_plugin("production-trace", version=ProductionTraceReader.version)(
    lambda dataset: ProductionTraceReader(dataset.trace_max_record_bytes)
)


@reader_plugin("synthetic-token", version="2")
def build_synthetic_reader(dataset):
    tokenizer = dataset.tokenizer
    if tokenizer is None:
        return SyntheticTokenReader()
    path = getattr(tokenizer, "path", None)
    if path is None:
        raise ValueError("auto tokenizer must be resolved before synthetic generation")
    return SyntheticTokenReader(
        tokenizer_path=path,
        trust_remote_code=tokenizer.trust_remote_code,
        tokenizer_fingerprint=tokenizer.fingerprint,
    )


@builder_plugin(
    "independent-request",
    version=IndependentRequestBuilder.version,
    unit_kind="independent",
)
def build_independent_request_builder(dataset):
    return IndependentRequestBuilder(
        batch_rows=dataset.ingest_batch_rows,
        batch_bytes=dataset.ingest_batch_bytes,
    )


@builder_plugin(
    "conversation-trace",
    version=ConversationTraceBuilder.version,
    unit_kind="conversation",
)
def build_conversation_trace_builder(dataset):
    return ConversationTraceBuilder(
        allow_user_key_fallback=dataset.allow_user_key_fallback,
        idle_gap_seconds=dataset.idle_gap_seconds,
    )


@TRANSFORMS.register("fixed-output-tokens")
def build_fixed_output_transform(output_tokens):
    return FixedOutputTokenTransform(output_tokens)


adapter_plugin(
    "openai-messages", version=OpenAIMessagesNormalizer.version,
    unit_kinds=("independent", "conversation")
)(lambda _dataset, _workload: AdapterComponents(OpenAIMessagesNormalizer()))
adapter_plugin("production-trace", version=ProductionTraceNormalizer.version)(
    lambda dataset, _workload: AdapterComponents(
        ProductionTraceNormalizer(
            body_allowlist=dataset.trace_body_allowlist,
            header_allowlist=dataset.trace_header_allowlist,
            max_record_bytes=dataset.trace_max_record_bytes,
            hmac_key=dataset.trace_hmac_key.get_secret_value(),
        )
    )
)
adapter_plugin("openai-completions", unit_kinds=("independent",), input_kinds=("completion",))(
    lambda _dataset, _workload: AdapterComponents(OpenAICompletionsNormalizer())
)
adapter_plugin("openai-embeddings", unit_kinds=("independent",), input_kinds=("embedding",))(
    lambda _dataset, _workload: AdapterComponents(OpenAIEmbeddingsNormalizer())
)


adapter_plugin("openai-rerank", unit_kinds=("independent",), input_kinds=("rerank",))(
    lambda _dataset, _workload: AdapterComponents(OpenAIRerankNormalizer())
)
adapter_plugin("openai-audio", unit_kinds=("independent",), input_kinds=("audio",))(
    lambda _dataset, _workload: AdapterComponents(OpenAIAudioNormalizer())
)


def _register_mapped_adapters() -> None:
    for name, recipe in DATASET_RECIPES.items():

        @adapter_plugin(name, unit_kinds=("independent",), tokenizer=True)
        def build_mapped_adapter(dataset, _workload, recipe=recipe):
            return AdapterComponents(
                MappedDatasetNormalizer(recipe, token_counter=_token_counter(dataset))
            )


def _register_conversation_adapters() -> None:
    for name in ("sharegpt-multi", "mt-bench", "loogle", "openai-conversation"):

        @adapter_plugin(
            name,
            unit_kinds=("conversation",),
            tokenizer=True,
            shared_prefix=name == "loogle",
            required_context="append-actual-output" if name == "mt-bench" else None,
        )
        def build_conversation_adapter(dataset, workload, name=name):
            context = getattr(workload, "context", None)
            context_mode = (
                ConversationContext.APPEND_ACTUAL
                if context is not None and context.kind == "append-actual-output"
                else ConversationContext.RECORDED
            )
            return AdapterComponents(
                ConversationTurnNormalizer(name, token_counter=_token_counter(dataset)),
                wrap_reader=lambda reader: ConversationTurnReader(
                    reader,
                    recipe=name,
                    context_mode=context_mode,
                    shared_prefix=dataset.shared_prefix,
                ),
            )


def _token_counter(dataset):
    tokenizer = dataset.tokenizer
    if tokenizer is None:
        return None
    path = getattr(tokenizer, "path", None)
    if path is None:
        raise ValueError("auto tokenizer must be resolved before dataset preparation")
    return TransformersTokenCounter(
        str(path),
        trust_remote_code=tokenizer.trust_remote_code,
        fingerprint=tokenizer.fingerprint,
    )


_register_mapped_adapters()
_register_conversation_adapters()
