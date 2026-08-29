"""Abstract Dataset Plugin contract and Chassis-owned compile helpers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator, Mapping
from functools import cached_property
from typing import Any

from pydantic import BaseModel

from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.corpus import (
    InputKind,
    Sample,
    HistoricalTokenUsage,
)
from perf_benchmark.corpus.normalization import (
    InputBatch,
    NormalizationResult,
    Normalizer,
    canonical_result,
    source_values,
)
from perf_benchmark.plugins.dataset.support import EmptyDatasetSettings
from perf_benchmark.plugins.dataset import support as dataset_support
from perf_benchmark.datasets.recipes.spec import MappedDatasetSpec
from perf_benchmark.plugins.host.registry import PluginRegistry, PluginSpec
from perf_benchmark.plugins.host.contracts import (
    DatasetCapabilities,
    DatasetProvider,
    DefinitionCompileContext,
)
from perf_benchmark.plugins.dataset.common import (
    GeneratedDatasetPluginConfig,
    SourceDatasetPluginConfig,
    generated_dataset_config,
    settings_from_config,
    source_config_model,
    source_dataset_config,
)


class DatasetPlugin(ABC):
    """Abstract Dataset Plugin: one dataset shape, one package, one plugin identity.

    Concrete Plugins implement the dataset-specific properties below. The Chassis
    compiles plugin configuration into ``DatasetConfig`` and, for source-backed
    shapes, publishes the Dataset Provider + Record Normalizer.
    """

    version = "1"

    @property
    @abstractmethod
    def plugin(self) -> str:
        """Canonical Dataset Plugin identity (for example ``gsm8k-dataset``)."""

    @property
    @abstractmethod
    def config_model(self) -> type[BaseModel]:
        """Strict configuration model for this dataset shape."""

    @abstractmethod
    def create(
        self, config: BaseModel, context: DefinitionCompileContext
    ) -> DatasetProvider:
        """Compile plugin configuration into the Dataset Provider Host Contract."""

    def __call__(
        self, config: BaseModel, context: DefinitionCompileContext
    ) -> DatasetConfig:
        return self.create(config, context)

    def spec(self) -> PluginSpec:
        return PluginSpec(
            name=self.plugin,
            kind="dataset",
            version=self.version,
            config_model=self.config_model,
            factory=self,
            capabilities={
                "dataset": {
                    "source_backed": isinstance(self, SourceDatasetPlugin),
                    **(
                        self.capabilities.as_dict()
                        if isinstance(self, SourceDatasetPlugin)
                        else {}
                    ),
                }
            },
            source=type(self).__module__,
        )

    def register(self, registry: PluginRegistry) -> None:
        registry.register(self.spec())


class SourceDatasetPlugin(DatasetPlugin):
    """Source-backed Dataset Plugin with one normalizer implementation."""

    @property
    @abstractmethod
    def settings_model(self) -> type[BaseModel]:
        """Strict Dataset settings model (may be empty)."""

    @property
    @abstractmethod
    def capabilities(self) -> DatasetCapabilities:
        """Typed preparation capabilities published to the Chassis."""

    @abstractmethod
    def create_normalizer(self, settings: Mapping[str, Any]) -> Normalizer:
        """Return the Record Normalizer for validated Dataset settings."""

    @cached_property
    def config_model(self) -> type[BaseModel]:
        return source_config_model(self.plugin, self.settings_model)

    def create(
        self, config: SourceDatasetPluginConfig, context: DefinitionCompileContext
    ) -> DatasetProvider:
        settings = settings_from_config(config)
        return DatasetProvider(
            config=source_dataset_config(config, context, plugin=self.plugin),
            capabilities=self.capabilities,
            create_normalizer=lambda: self.create_normalizer(settings),
        )


class MappedRecipeDatasetPlugin(SourceDatasetPlugin):
    """Chassis capability: map a ``MappedDatasetSpec`` into chat Canonical records."""

    settings_model = EmptyDatasetSettings
    capabilities = DatasetCapabilities(
        (InputKind.CHAT,),
        ("independent",),
        tokenizer_supported=True,
    )

    @property
    @abstractmethod
    def recipe(self) -> MappedDatasetSpec:
        """Prompt/answer mapping for this recipe-shaped dataset."""

    def create_normalizer(self, settings: Mapping[str, Any]) -> Normalizer:
        del settings
        return MappedRecipeRecordNormalizer(self.plugin, self.recipe)


class ConversationDatasetPlugin(SourceDatasetPlugin):
    """Chassis capability: expand a conversation source into Canonical turns."""

    settings_model = EmptyDatasetSettings
    version = "2"
    accumulate_history = True
    live_text_continuation = False

    @property
    @abstractmethod
    def unit_kinds(self) -> tuple[str, ...]:
        """Whether this conversation shape supports independent and/or session units."""

    @abstractmethod
    def conversation_pairs(
        self, row: Mapping[str, Any], source_ref: str
    ) -> tuple[tuple[str, str | None], ...]:
        """Extract ordered (user, assistant) turns from one source row."""

    @property
    def capabilities(self) -> DatasetCapabilities:
        return DatasetCapabilities(
            (InputKind.CHAT,),
            self.unit_kinds,
            tokenizer_supported=True,
            live_text_continuation=self.live_text_continuation,
        )

    def create_normalizer(self, settings: Mapping[str, Any]) -> Normalizer:
        del settings
        return ConversationRecordNormalizer(self)


class IndependentDatasetPlugin(SourceDatasetPlugin):
    """Chassis capability: one independent Canonical record per source row."""

    settings_model = EmptyDatasetSettings
    version = "2"
    media_kinds: tuple[str, ...] = ()

    @property
    @abstractmethod
    def input_kind(self) -> InputKind:
        """Canonical input kind emitted by this independent shape."""

    @abstractmethod
    def normalize_row(
        self, batch: InputBatch, index: int
    ) -> Sample:
        """Normalize one source row into a Canonical workload record."""

    @property
    def capabilities(self) -> DatasetCapabilities:
        return DatasetCapabilities(
            input_kinds=(self.input_kind,),
            unit_kinds=("independent",),
            media_kinds=self.media_kinds,
        )

    def create_normalizer(self, settings: Mapping[str, Any]) -> Normalizer:
        del settings
        return IndependentRecordNormalizer(self.normalize_row)


class GeneratedDatasetPluginBase(DatasetPlugin):
    """Source-free generation Dataset Plugin (no normalizer)."""

    plugin = "generated-dataset"
    config_model = GeneratedDatasetPluginConfig

    def create(
        self, config: GeneratedDatasetPluginConfig, context: DefinitionCompileContext
    ) -> DatasetProvider:
        return DatasetProvider(generated_dataset_config(config, context))


class MappedRecipeRecordNormalizer:
    """Normalize a Chassis recipe ``MappedDatasetSpec`` into chat Canonical records."""

    def __init__(self, dataset_plugin: str, spec: MappedDatasetSpec) -> None:
        self.dataset_plugin = dataset_plugin
        self.spec = spec

    def normalize(self, batch: InputBatch) -> NormalizationResult:
        return canonical_result(
            batch,
            (self._normalize(batch, index) for index in range(batch.records.num_rows)),
            accepted_source_counts=_accepted_one_per_source(batch),
        )

    def _normalize(self, batch: InputBatch, index: int) -> Sample:
        source_ref = batch.context.source_references[index]
        source_order = batch.context.source_orders[index]
        row = _row(batch, index)
        mapped = self.spec.map_record(row)
        request_id = row.get("id", row.get("task_id")) or mapped.source_request_id
        return Sample(
            source_request_id=str(request_id or dataset_support._stable_id(source_ref)),
            request_projection_id=str(request_id or dataset_support._stable_id(source_ref)),
            model_input=ChatInput((Message("user", mapped.prompt),)),
            input_kind=InputKind.CHAT,
            source_order=source_order,
            historical_usage=HistoricalTokenUsage(
                dataset_support._optional_non_negative_int(row.get("input_len"), source_ref),
                dataset_support._optional_non_negative_int(row.get("output_len"), source_ref),
            ),
            historical_response=mapped.answer,
            metadata={
                "recipe": self.dataset_plugin,
                "answer_chars": None if mapped.answer is None else len(mapped.answer),
            },
        )


class ConversationRecordNormalizer:
    def __init__(self, plugin: ConversationDatasetPlugin) -> None:
        self.plugin = plugin

    def normalize(self, batch: InputBatch) -> NormalizationResult:
        pairs_by_index = {
            index: self.plugin.conversation_pairs(
                source_values(batch, index),
                batch.context.source_references[index],
            )
            for index in range(batch.records.num_rows)
        }
        return canonical_result(
            batch,
            (
                record
                for index, pairs in pairs_by_index.items()
                for record in self._normalize_source(batch, index, pairs)
            ),
            accepted_source_counts={
                batch.context.source_references[index]: len(pairs)
                for index, pairs in pairs_by_index.items()
            },
        )

    def _normalize_source(
        self,
        batch: InputBatch,
        index: int,
        pairs: tuple[tuple[str, str | None], ...],
    ) -> Iterator[Sample]:
        source_ref = batch.context.source_references[index]
        row = source_values(batch, index)
        if not isinstance(row, Mapping):
            raise ValueError(f"{source_ref}: expected a conversation object")
        conversation_id = row.get("id")
        if not isinstance(conversation_id, str) or not conversation_id:
            raise ValueError(f"{source_ref}: conversation identity is required")
        user_key = row.get("user_key")
        if user_key is not None and (not isinstance(user_key, str) or not user_key):
            raise ValueError(f"{source_ref}: user_key must be non-empty text")
        created = dataset_support._optional_datetime(row.get("created"), source_ref)
        history: list[Message] = []
        for ordinal, (user_text, answer) in enumerate(pairs):
            current = Message("user", user_text)
            messages = (current,) if not self.plugin.accumulate_history else (*history, current)
            yield Sample(
                source_request_id=f"{conversation_id}:{ordinal}",
                model_input=ChatInput(messages),
                input_kind=InputKind.CHAT,
                source_order=batch.context.source_orders[index] * 1_000_000 + ordinal,
                request_projection_id=(
                    conversation_id if ordinal == len(pairs) - 1 else None
                ),
                user_key=user_key,
                conversation_key=conversation_id,
                session_key=conversation_id,
                turn_ordinal=ordinal,
                source_created_at=created,
                historical_response=answer,
                metadata={"dataset_plugin": self.plugin.plugin},
            )
            if self.plugin.accumulate_history:
                if not isinstance(answer, str) or not answer:
                    raise ValueError(
                        f"{source_ref}: recorded conversation requires assistant answers"
                    )
                history.extend((current, Message("assistant", answer)))


class IndependentRecordNormalizer:
    def __init__(
        self, normalize: Callable[[InputBatch, int], Sample]
    ) -> None:
        self._normalize = normalize

    def normalize(self, batch: InputBatch) -> NormalizationResult:
        return canonical_result(
            batch,
            (self._normalize(batch, index) for index in range(batch.records.num_rows)),
            accepted_source_counts=_accepted_one_per_source(batch),
        )


def nonempty_text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} must be non-empty text")
    return value


def _row(batch: InputBatch, index: int) -> dict[str, Any]:
    row = source_values(batch, index)
    if not isinstance(row, Mapping):
        raise ValueError(f"{batch.context.source_references[index]}: expected an object")
    return dict(row)


def _accepted_one_per_source(batch: InputBatch) -> dict[str, int]:
    return {source_ref: 1 for source_ref in batch.context.source_references}


__all__ = [
    "ConversationDatasetPlugin",
    "ConversationRecordNormalizer",
    "DatasetPlugin",
    "GeneratedDatasetPluginBase",
    "IndependentDatasetPlugin",
    "IndependentRecordNormalizer",
    "MappedRecipeDatasetPlugin",
    "MappedRecipeRecordNormalizer",
    "SourceDatasetPlugin",
    "nonempty_text",
]
