from collections.abc import Mapping

from perf_benchmark.datasets.recipes.spec import MappedDatasetSpec, MappedRecord
from perf_benchmark.datasets.recipes.support import boxed_prompt, optional_text, text


def _map_record(row: Mapping[str, object]) -> MappedRecord:
    return MappedRecord(boxed_prompt(text(row, "question")), optional_text(row.get("answer")))


RECIPE = MappedDatasetSpec("gsm8k", _map_record)
