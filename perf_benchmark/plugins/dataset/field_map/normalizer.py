"""field-map Record Normalizer owned by the Dataset Plugin package."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.corpus import InputKind, Sample
from perf_benchmark.corpus.normalization import (
    InputBatch,
    NormalizationResult,
    canonical_result,
    source_values,
)


def _accepted_one_per_source(batch: InputBatch) -> dict[str, int]:
    return {source_ref: 1 for source_ref in batch.context.source_references}


def _stable_id(source_ref: str) -> str:
    return hashlib.sha256(source_ref.encode()).hexdigest()


def _required_text(row: Mapping[str, Any], field_name: str, source_ref: str) -> str:
    value = row.get(field_name)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{source_ref}: {field_name} must be non-empty text")
    return value


def _row(batch: InputBatch, index: int) -> dict[str, Any]:
    row = source_values(batch, index)
    if not isinstance(row, Mapping):
        raise ValueError(f"{batch.context.source_references[index]}: expected an object")
    return dict(row)


class FieldMapRecordNormalizer:
    """Map configured source keys into a single-turn chat Canonical record."""

    def __init__(self, settings: Mapping[str, Any]) -> None:
        self.prompt_field = str(settings["prompt"])
        answer = settings.get("answer")
        self.answer_field = None if answer is None else str(answer)
        identity = settings.get("id")
        self.id_field = None if identity is None else str(identity)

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
        prompt = _required_text(row, self.prompt_field, source_ref)
        answer = None
        if self.answer_field is not None and self.answer_field in row:
            value = row.get(self.answer_field)
            if value is not None and not isinstance(value, str):
                raise ValueError(f"{source_ref}: {self.answer_field} must be text")
            answer = value
        request_id = None
        if self.id_field is not None:
            request_id = row.get(self.id_field)
            if request_id is not None and (
                not isinstance(request_id, str) or not request_id
            ):
                raise ValueError(f"{source_ref}: {self.id_field} must be non-empty text")
        if request_id is None:
            request_id = row.get("id", row.get("task_id"))
        return Sample(
            source_request_id=str(request_id or _stable_id(source_ref)),
            request_projection_id=str(request_id or _stable_id(source_ref)),
            model_input=ChatInput((Message("user", prompt),)),
            input_kind=InputKind.CHAT,
            source_order=source_order,
            historical_response=answer,
            metadata={"dataset_plugin": "field-map-dataset", "prompt_field": self.prompt_field},
        )


__all__ = ["FieldMapRecordNormalizer"]
