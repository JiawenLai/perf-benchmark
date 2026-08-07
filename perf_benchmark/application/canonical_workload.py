from __future__ import annotations

from perf_benchmark.application.canonical_protocol import validate_protocol_input_kind
from perf_benchmark.datasets.preparation.downstream import materialize_workload
from perf_benchmark.datasets.preparation.construction import WorkloadConstruction


def materialize_canonical_workload(
    candidates, records, *, construction: WorkloadConstruction, protocol: str
):
    selected = tuple(candidates)
    for candidate in selected:
        validate_protocol_input_kind(candidate.input_kind, protocol)
    return materialize_workload(selected, records, construction=construction)


__all__ = ["materialize_canonical_workload"]
