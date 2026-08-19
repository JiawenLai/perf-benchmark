from __future__ import annotations

from perf_benchmark.core.runtime_adapter import CancellationPropagation, RuntimeAdapter


class FakeRuntimeAdapter:
    async def execute(self, spec, observer):
        return spec

    async def cancel(self, attempt_id: str) -> CancellationPropagation:
        return CancellationPropagation(accepted=False)

    async def close(self) -> None:
        return None


def test_runtime_adapter_is_a_small_transport_port() -> None:
    adapter = FakeRuntimeAdapter()

    assert isinstance(adapter, RuntimeAdapter)
    assert hasattr(adapter, "execute")
    assert hasattr(adapter, "cancel")
    assert hasattr(adapter, "close")
