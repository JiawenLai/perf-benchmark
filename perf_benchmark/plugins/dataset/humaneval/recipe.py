from collections.abc import Mapping

from perf_benchmark.datasets.recipes.spec import MappedDatasetSpec, MappedRecord
from perf_benchmark.datasets.recipes.support import optional_text, text


def _map_record(row: Mapping[str, object]) -> MappedRecord:
    prompt = text(row, "prompt")
    return MappedRecord(
        "Write a solution to the following problem and make sure that it passes "
        f"the tests:\n```python\n{prompt}\n```",
        optional_text(row.get("canonical_solution")),
    )


RECIPE = MappedDatasetSpec("humaneval", _map_record)
