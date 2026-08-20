"""Public import names for Chassis-owned Plugin contracts."""

from perf_benchmark.plugin_contracts import (
    DefinitionCompileContext,
    SelectionCompilation,
    WorkloadCompilation,
)

WorkloadContract = WorkloadCompilation
ProtocolContract = object


__all__ = [
    "DefinitionCompileContext",
    "ProtocolContract",
    "SelectionCompilation",
    "WorkloadCompilation",
    "WorkloadContract",
]
