from collections.abc import Mapping

from perf_benchmark.datasets.recipes.spec import MappedDatasetSpec, MappedRecord
from perf_benchmark.datasets.recipes.support import text


def _map_record(row: Mapping[str, object]) -> MappedRecord:
    return MappedRecord(text(row, "question"))


RECIPE = MappedDatasetSpec("longbench_v1", _map_record)
