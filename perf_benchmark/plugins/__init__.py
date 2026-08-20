"""Official independent Plugins shipped with the Chassis distribution."""

from __future__ import annotations

from perf_benchmark.plugin_catalog import IndependentPluginCatalog
from perf_benchmark.plugins.dataset.jsonl import register as register_jsonl_dataset
from perf_benchmark.plugins.protocol.openai_chat import register as register_openai_chat
from perf_benchmark.plugins.workload.fixed_concurrency import (
    register as register_fixed_concurrency,
)


def register(catalog: IndependentPluginCatalog) -> None:
    """Register the ticket-01 vertical slice through the normal entry-point contract."""

    register_jsonl_dataset(catalog)
    register_fixed_concurrency(catalog)
    register_openai_chat(catalog)


__all__ = ["register"]
