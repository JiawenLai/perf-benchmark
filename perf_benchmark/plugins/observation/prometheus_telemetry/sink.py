"""Prometheus exposition sink owned by the prometheus-telemetry Observation Plugin."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from perf_benchmark.application.observability.telemetry import TelemetrySample

_UNDERSCORE = "_"


class PrometheusTelemetrySink:
    """Bounded in-memory Prometheus exposition sink."""

    def __init__(self, *, max_series: int = 256) -> None:
        if max_series <= 0:
            raise ValueError("max_series must be positive")
        self._max_series = max_series
        self._latest: dict[tuple[str, str, str], float] = {}
        self._published = 0
        self._dropped = 0

    async def publish(self, sample: TelemetrySample) -> None:
        for name, value in sample.values.items():
            key = (sample.run_id, sample.trial_id, name)
            if key not in self._latest and len(self._latest) >= self._max_series:
                self._dropped += 1
                continue
            self._latest[key] = float(value)
        self._published += 1

    async def close(self) -> None:
        return None

    @property
    def dropped(self) -> int:
        return self._dropped

    def render(self) -> str:
        lines = [
            "# TYPE perf_benchmark_telemetry_samples_total counter",
            f"perf_benchmark_telemetry_samples_total {self._published}",
            "# TYPE perf_benchmark_telemetry_samples_dropped_total counter",
            f"perf_benchmark_telemetry_samples_dropped_total {self._dropped}",
        ]
        for (run_id, trial_id, name), value in sorted(self._latest.items()):
            metric = _metric_name(name)
            labels = f'run_id="{_label(run_id)}",trial_id="{_label(trial_id)}"'
            lines.append(f"perf_benchmark_telemetry_{metric}{{{labels}}} {value}")
        return "\n".join(lines) + "\n"


def _metric_name(name: str) -> str:
    return "".join(char if char.isalnum() else _UNDERSCORE for char in name).strip(
        _UNDERSCORE
    )


def _label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


__all__ = ["PrometheusTelemetrySink"]
