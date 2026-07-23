"""The explicit recipe registry.

Adding a mapped dataset means adding one recipe module and one entry here;
the normalizer and pipeline remain unchanged.
"""

from types import MappingProxyType

from . import alpaca, gsm8k, humaneval, longbench, math500, mbpp, openqa, sharegpt_single
from .spec import MappedDatasetSpec

DATASET_RECIPES = MappingProxyType(
    {
        "alpaca": MappedDatasetSpec("alpaca", alpaca.map_record),
        "gsm8k": MappedDatasetSpec("gsm8k", gsm8k.map_record),
        "humaneval": MappedDatasetSpec("humaneval", humaneval.map_record),
        "longbench_v1": MappedDatasetSpec("longbench_v1", longbench.map_record),
        "mbpp": MappedDatasetSpec("mbpp", mbpp.map_record),
        "math500": MappedDatasetSpec("math500", math500.map_record),
        "openqa": MappedDatasetSpec("openqa", openqa.map_record),
        "sharegpt-single": MappedDatasetSpec("sharegpt-single", sharegpt_single.map_record),
    }
)
