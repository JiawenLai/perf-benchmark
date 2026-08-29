# Optional, bounded server-side diagnostics plugins.

from __future__ import annotations

import logging

from perf_benchmark.core.memory import mb_to_bytes
from perf_benchmark.plugins.host.activation import PluginActivation
from perf_benchmark.protocols.server_diagnostics import (
    MEDIA_TYPES as _MEDIA_TYPES,
    PARSER_VERSION as _PARSER_VERSION,
    PrometheusSnapshot as _Snapshot,
    fetch_prometheus_snapshot,
)


_LOG = logging.getLogger(__name__)
_AVAILABLE, _UNAVAILABLE_ERROR, _SPACE = "available", "error", " "


class PrometheusCountersCollector:
    name = "prometheus-counters"
    version = "1"

    def __init__(self, target, config, api_key: str = "") -> None:
        self._target_config, self.path, self.names = (
            (target, config),
            config.path,
            tuple(config.metric_names),
        )
        self.available, self.failure = None, None
        self.on_unavailable, self.limit, self.url = (
            config.on_unavailable,
            mb_to_bytes(config.max_response_mb, "target.server_diagnostics.max_response_mb"),
            f"{target.base_url.rstrip('/')}/{self.path.lstrip('/')}",
        )
        self.headers, self.timeout_s = (
            {
                **target.extra_headers,
                **({"Authorization": f"Bearer {api_key}"} if api_key else {}),
            },
            min(float(target.protocol.timeout_s), 30.0),
        )

    def with_api_key(self, api_key: str) -> "PrometheusCountersCollector":
        return type(self)(*self._target_config, api_key)

    async def probe(self) -> dict[str, object]:
        try:
            snapshot = await self._snapshot()
            self.available = True
            result = self._report("available")
            result["content_type"] = snapshot.content_type
            result["probe_hash"] = snapshot.body_hash
            return result
        except Exception as error:
            return self._unavailable(_reason(error))

    def restore_probe(self, result: dict[str, object]) -> None:
        """Restore non-secret capability state on a runtime-bound collector."""
        self.available = result.get("status") == _AVAILABLE
        self.failure = None if self.available else str(result.get("reason") or "unavailable")

    async def capture(self) -> _Snapshot | None:
        if self.available is not True:
            return None
        try:
            return await self._snapshot()
        except Exception as error:
            self._unavailable(_reason(error))
            return None

    def delta(self, before: _Snapshot | None, after: _Snapshot | None) -> dict[str, object]:
        if before is None or after is None:
            result = self._report("unavailable")
            result["reason"] = self.failure or "snapshot_unavailable"
            return result
        if (
            before.restart_marker is not None
            and after.restart_marker is not None
            and before.restart_marker != after.restart_marker
        ):
            return self._unavailable("server_restart")
        metrics: dict[str, object] = {}
        for name in self.names:
            left = {key: value for key, value in before.series.items() if key[0] == name}
            right = {key: value for key, value in after.series.items() if key[0] == name}
            if set(left) != set(right):
                return self._unavailable("label_set_changed")
            initial, final = sum(left.values()), sum(right.values())
            if final < initial:
                return self._unavailable("counter_reset")
            metrics[name] = {"before": initial, "after": final, "delta": final - initial}
        return {
            "status": "ok",
            "endpoint": self.path,
            "parser_version": _PARSER_VERSION,
            "before_hash": before.body_hash,
            "after_hash": after.body_hash,
            "metrics": metrics,
        }

    async def _snapshot(self) -> _Snapshot:
        return await fetch_prometheus_snapshot(
            self.url, self.headers, self.timeout_s, self.limit, self.names
        )

    def _report(self, status: str) -> dict[str, object]:
        return {"status": status, "endpoint": self.path, "parser_version": _PARSER_VERSION}

    def _unavailable(self, reason: str) -> dict[str, object]:
        self.available = False
        self.failure = reason
        result = self._report("unavailable")
        result["reason"] = reason
        _LOG.warning("server_diagnostics_unavailable plugin=%s reason=%s", self.name, reason)
        if self.on_unavailable == _UNAVAILABLE_ERROR:
            raise ValueError(f"server diagnostics unavailable: {reason}")
        return result


def _reason(error: Exception) -> str:
    message = str(error)
    return message if message and _SPACE not in message else type(error).__name__


def configured_target_diagnostics_bindings(target) -> tuple[PluginActivation, ...]:
    bindings = []
    for order, config in enumerate(target.server_diagnostics):
        collector = _build_diagnostic(config.kind, target, config)
        bindings.append(
            PluginActivation(
                name=config.kind,
                plugin=config.kind,
                version="1",
                scope="execution",
                config=config.model_dump(mode="json", exclude={"kind"}),
                criticality="best-effort",
                provides=("target-diagnostics",),
                manifest={"capabilities": {"lifecycle": "trial", "media_types": _MEDIA_TYPES}},
                factory=collector,
                order=order,
            )
        )
    return tuple(bindings)


_SERVER_DIAGNOSTIC_FACTORIES = {
    "prometheus-counters": lambda target, config: PrometheusCountersCollector(target, config),
}


def _build_diagnostic(kind: str, target, config) -> PrometheusCountersCollector:
    factory = _SERVER_DIAGNOSTIC_FACTORIES.get(kind)
    if factory is None:
        raise ValueError(f"unknown server-diagnostics plugin {kind!r}")
    return factory(target, config)
