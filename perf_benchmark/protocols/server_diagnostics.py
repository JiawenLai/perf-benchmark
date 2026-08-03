from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from typing import Protocol, TypeAlias

import aiohttp

from perf_benchmark.core.memory import mb_to_bytes
from perf_benchmark.core.plugins import PluginBinding, PluginRegistry


DiagnosticReport: TypeAlias = dict[str, object]


@dataclass(frozen=True, slots=True)
class DiagnosticCapture:
    body_hash: str
    content_type: str
    series: dict[tuple[str, str], float]
    restart_marker: float | None


class ServerDiagnosticCollector(Protocol):
    binding_id: str
    name: str

    async def probe(self) -> DiagnosticReport: ...

    async def capture(self) -> DiagnosticCapture | None: ...

    def delta(
        self,
        before: DiagnosticCapture | None,
        after: DiagnosticCapture | None,
    ) -> DiagnosticReport: ...


ServerDiagnosticFactory: TypeAlias = Callable[[], ServerDiagnosticCollector]
SERVER_DIAGNOSTICS = PluginRegistry[
    Callable[[object, object, str], ServerDiagnosticCollector]
]("server-diagnostics")
_LOG = logging.getLogger(__name__)
_MEDIA_TYPES = ("text/plain", "application/openmetrics-text")
_PARSER_VERSION = "prometheus-text-v1"
_COUNTER_TYPE = "counter"


class PrometheusCountersCollector:
    name = "prometheus-counters"

    def __init__(self, target, config, binding_id: str) -> None:
        self.binding_id = binding_id
        self.path = config.path
        self.names = tuple(config.metric_names)
        self.failure: str | None = None
        self.fail_on_unavailable = config.fail_on_unavailable
        self.limit = mb_to_bytes(
            config.max_response_mb, "target.server_diagnostics.max_response_mb"
        )
        self.url = f"{target.base_url.rstrip('/')}/{self.path.lstrip('/')}"
        key = target.api_key.get_secret_value()
        self.headers = {
            **target.extra_headers,
            **({"Authorization": f"Bearer {key}"} if key else {}),
        }
        self.timeout_s = min(float(target.protocol.timeout_s), 30.0)

    async def probe(self) -> DiagnosticReport:
        try:
            snapshot = await self._snapshot()
            result = self._report("available")
            result["content_type"] = snapshot.content_type
            result["probe_hash"] = snapshot.body_hash
            return result
        except Exception as error:
            return self._unavailable(_reason(error))

    async def capture(self) -> DiagnosticCapture | None:
        try:
            return await self._snapshot()
        except Exception as error:
            self._unavailable(_reason(error))
            return None

    def delta(
        self,
        before: DiagnosticCapture | None,
        after: DiagnosticCapture | None,
    ) -> DiagnosticReport:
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

    async def _snapshot(self) -> DiagnosticCapture:
        timeout = aiohttp.ClientTimeout(total=self.timeout_s)
        async with aiohttp.ClientSession(trust_env=True) as session:
            async with session.get(self.url, headers=self.headers, timeout=timeout) as response:
                content_type = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
                if response.status != 200:
                    raise ValueError(f"http_{response.status}")
                if content_type not in _MEDIA_TYPES:
                    raise ValueError("content_type")
                body = bytearray()
                while chunk := await response.content.read(
                    min(65536, self.limit + 1 - len(body))
                ):
                    body.extend(chunk)
                    if len(body) > self.limit:
                        raise ValueError("response_too_large")
        return _parse_prometheus(bytes(body), content_type, self.names)

    def _report(self, status: str) -> dict[str, object]:
        return {"status": status, "endpoint": self.path, "parser_version": _PARSER_VERSION}

    def _unavailable(self, reason: str) -> dict[str, object]:
        self.failure = reason
        result = self._report("unavailable")
        result["reason"] = reason
        _LOG.warning("server_diagnostics_unavailable plugin=%s reason=%s", self.name, reason)
        if self.fail_on_unavailable:
            raise ValueError(f"server diagnostics unavailable: {reason}")
        return result


def _parse_prometheus(
    body: bytes, content_type: str, names: tuple[str, ...]
) -> DiagnosticCapture:
    wanted, series, types = set(names), {}, {}
    for line in body.decode("utf-8").splitlines():
        if line.startswith("# TYPE "):
            parts = line.split()
            if len(parts) == 4:
                types[parts[2]] = parts[3]
            continue
        if not line or line.startswith("#"):
            continue
        parts = line.rsplit(None, 1)
        if len(parts) != 2:
            raise ValueError("invalid_sample")
        sample, raw_value = parts
        name = sample.split("{", 1)[0]
        if name in wanted:
            try:
                series[(name, sample)] = float(raw_value)
            except ValueError as error:
                raise ValueError("invalid_sample") from error
    sampled = {key[0] for key in series}
    typed = {name for name in wanted if name in types or name.removesuffix("_total") in types}
    missing = wanted.difference(sampled).union(wanted.difference(typed))
    wrong = {
        name
        for name in wanted
        if types.get(name, types.get(name.removesuffix("_total"))) != _COUNTER_TYPE
    }
    if missing:
        raise ValueError("missing_counter")
    if wrong:
        raise ValueError("not_counter")
    return DiagnosticCapture(
        hashlib.sha256(body).hexdigest(),
        content_type,
        series,
        _restart_marker(body),
    )


def _restart_marker(body: bytes) -> float | None:
    for line in body.decode("utf-8").splitlines():
        if line.startswith("process_start_time_seconds "):
            try:
                return float(line.rsplit(None, 1)[1])
            except ValueError:
                return None
    return None


def _reason(error: Exception) -> str:
    message = str(error)
    return message if message and len(message.split()) == 1 else type(error).__name__


def configured_server_diagnostics_bindings(target) -> tuple[PluginBinding, ...]:
    bindings = []
    for order, config in enumerate(target.server_diagnostics):
        spec = SERVER_DIAGNOSTICS.resolve(config.kind)
        collector_factory: ServerDiagnosticFactory = partial(
            spec.factory, target, config, f"{spec.name}[{order}]"
        )
        bindings.append(
            replace(
                spec.binding(
                    config=config.model_dump(mode="json", exclude={"kind"}),
                    order=order,
                    criticality="best-effort",
                ),
                factory=collector_factory,
            )
        )
    return tuple(bindings)


SERVER_DIAGNOSTICS.register(
    "prometheus-counters",
    lambda target, config, binding_id: PrometheusCountersCollector(
        target, config, binding_id
    ),
    capabilities={"lifecycle": "trial", "media_types": _MEDIA_TYPES},
)
