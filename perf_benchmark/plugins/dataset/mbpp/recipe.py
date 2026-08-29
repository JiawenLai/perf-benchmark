from collections.abc import Mapping

from perf_benchmark.datasets.recipes.spec import MappedDatasetSpec, MappedRecord
from perf_benchmark.datasets.recipes.support import optional_text


def _map_record(row: Mapping[str, object]) -> MappedRecord:
    prompt = row.get("prompt") or row.get("text")
    if not isinstance(prompt, str) or not prompt:
        raise ValueError("missing prompt or text")
    return MappedRecord(prompt, optional_text(row.get("code")))


RECIPE = MappedDatasetSpec("mbpp", _map_record)
