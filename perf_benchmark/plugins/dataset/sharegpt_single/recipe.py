from collections.abc import Mapping

from perf_benchmark.datasets.recipes.common import conversation_pairs
from perf_benchmark.datasets.recipes.spec import MappedDatasetSpec, MappedRecord


def _map_record(row: Mapping[str, object]) -> MappedRecord:
    return MappedRecord(*conversation_pairs(row)[0])


RECIPE = MappedDatasetSpec("sharegpt-single", _map_record)
