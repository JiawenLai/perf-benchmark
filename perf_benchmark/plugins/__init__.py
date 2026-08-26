"""Independent Plugins shipped with the Chassis distribution."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from perf_benchmark.plugins.catalog import IndependentPluginCatalog


def register(catalog: IndependentPluginCatalog) -> None:
    """Register all Plugins through the normal entry-point contract."""

    from perf_benchmark.plugins.dataset.jsonl import register as register_jsonl_dataset
    from perf_benchmark.plugins.dataset.openai_messages import (
        register as register_openai_messages_dataset,
    )
    from perf_benchmark.plugins.dataset.sharegpt import register as register_sharegpt_dataset
    from perf_benchmark.plugins.delivery import register as register_delivery
    from perf_benchmark.plugins.protocol import register as register_protocols
    from perf_benchmark.plugins.selection.default import register as register_selection
    from perf_benchmark.plugins.workload.fixed_concurrency import (
        register as register_fixed_concurrency,
    )
    from perf_benchmark.plugins.workload.fixed_active_sessions import (
        register as register_fixed_active_sessions,
    )
    from perf_benchmark.plugins.workload.historical_replay import (
        register as register_historical_replay,
    )
    from perf_benchmark.plugins.workload.request_rate import register as register_request_rate
    from perf_benchmark.plugins.workload.session_request_rate import (
        register as register_session_request_rate,
    )

    register_jsonl_dataset(catalog)
    register_openai_messages_dataset(catalog)
    register_sharegpt_dataset(catalog)
    register_selection(catalog)
    register_fixed_concurrency(catalog)
    register_request_rate(catalog)
    register_historical_replay(catalog)
    register_fixed_active_sessions(catalog)
    register_session_request_rate(catalog)
    register_protocols(catalog)
    register_delivery(catalog)


__all__ = ["register"]
