from collections.abc import Mapping

from perf_benchmark.datasets.recipes.spec import MappedDatasetSpec, MappedRecord
from perf_benchmark.datasets.recipes.support import optional_text, text


def _map_record(row: Mapping[str, object]) -> MappedRecord:
    instruction, context = text(row, "instruction"), row.get("input")
    prompt = (
        instruction
        if not isinstance(context, str) or not context
        else f"{instruction}\n{context}"
    )
    return MappedRecord(prompt, optional_text(row.get("output")))


RECIPE = MappedDatasetSpec("longalpaca", _map_record)
