from __future__ import annotations

from perf_benchmark.application.preparation.canonical_protocol import validate_protocol_input_kind
from perf_benchmark.datasets.preparation.construction import WorkloadConstruction


def materialize_canonical_workload(
    candidates, records, *, construction: WorkloadConstruction, protocol: str, protocol_capabilities
):
    selected = tuple(candidates)
    for candidate in selected:
        validate_protocol_input_kind(candidate.input_kind, protocol, protocol_capabilities)
    return construction.materialize(selected, records)


__all__ = ["materialize_canonical_workload"]
