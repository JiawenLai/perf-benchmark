"""The explicit recipe registry.

Adding a mapped dataset means adding one recipe module and one entry here;
the normalizer and pipeline remain unchanged.
"""

from types import MappingProxyType

from . import alpaca, code_review, filtered, gsm8k, humaneval, jsonkv, longbench, math500, mbpp
from . import openqa, sharegpt_single, spreadsheet
from .spec import MappedDatasetSpec

DATASET_RECIPES = MappingProxyType(
    {
        "alpaca": MappedDatasetSpec("alpaca", alpaca.map_record),
        "code-review": MappedDatasetSpec("code-review", code_review.map_record),
        "filtered": MappedDatasetSpec("filtered", filtered.map_record),
        "gsm8k": MappedDatasetSpec("gsm8k", gsm8k.map_record),
        "humaneval": MappedDatasetSpec("humaneval", humaneval.map_record),
        "jsonkv": MappedDatasetSpec("jsonkv", jsonkv.map_record),
        "longbench_v1": MappedDatasetSpec("longbench_v1", longbench.map_record),
        "mbpp": MappedDatasetSpec("mbpp", mbpp.map_record),
        "math500": MappedDatasetSpec("math500", math500.map_record),
        "mediway": MappedDatasetSpec("mediway", spreadsheet.map_record),
        "openqa": MappedDatasetSpec("openqa", openqa.map_record),
        "sale-agent": MappedDatasetSpec("sale-agent", spreadsheet.map_record),
        "sharegpt-single": MappedDatasetSpec("sharegpt-single", sharegpt_single.map_record),
        "sznsh": MappedDatasetSpec("sznsh", spreadsheet.map_record),
    }
)
