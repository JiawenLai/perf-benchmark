# Common normalizer for one-record prompt/answer recipes. Recipe modules only translate
# source rows; token counting, IDs, and canonical requests stay centralized here.

from __future__ import annotations

from collections.abc import Mapping

from perf_benchmark.core.models import ChatInput, Message, NormalizedRequest
from perf_benchmark.datasets.io.readers import RawRecord
from perf_benchmark.datasets.batches import normalize_raw_json_batch
from perf_benchmark.datasets.recipes.spec import MappedDatasetSpec
from perf_benchmark.datasets.recipes.support import integer, stable_id


class MappedDatasetNormalizer:
    version = "1"

    def __init__(self, spec: MappedDatasetSpec, *, token_counter=None) -> None:
        self.spec = spec
        self.token_counter = token_counter
        counter_id = "" if token_counter is None else f":{token_counter.name}:{token_counter.version}"
        self.name = f"mapped-chat:{spec.name}{counter_id}"

    def normalize_batch(self, batch):
        return normalize_raw_json_batch(batch, self._normalize)

    def normalize(self, raw: RawRecord) -> NormalizedRequest:
        return self._normalize(raw.value, raw.source_ref)

    def _normalize(self, value: object, source_ref: str) -> NormalizedRequest:
        if not isinstance(value, Mapping):
            raise ValueError(f"{source_ref}: expected an object")
        row = dict(value)
        if isinstance(row.get("prompt"), str) and "input_len" in row:
            from perf_benchmark.datasets.recipes.spec import MappedRecord

            mapped = MappedRecord(row["prompt"])
        else:
            mapped = self.spec.map_record(row)
        input_tokens = integer(row.get("input_len"))
        output_tokens = integer(row.get("output_len"))
        if input_tokens is None:
            input_tokens = mapped.input_tokens
        if output_tokens is None:
            output_tokens = mapped.output_tokens
        if self.token_counter is not None:
            if input_tokens is None:
                input_tokens = self.token_counter.count(mapped.prompt)
            if output_tokens is None and mapped.answer is not None:
                output_tokens = self.token_counter.count(mapped.answer)
        request_id = row.get("id", row.get("task_id"))
        if request_id in (None, ""):
            request_id = mapped.source_request_id
        return NormalizedRequest(
            source_request_id=(
                stable_id(source_ref) if request_id in (None, "") else str(request_id)
            ),
            input=ChatInput((Message("user", mapped.prompt),)),
            user_key=None,
            conversation_key=None,
            created_at=None,
            completed_at=None,
            stable_sequence=None,
            expected_input_tokens=input_tokens,
            expected_output_tokens=output_tokens,
            metadata={
                "source_ref": source_ref,
                "recipe": self.spec.name,
                "answer_chars": len(mapped.answer) if mapped.answer is not None else None,
            },
        )
