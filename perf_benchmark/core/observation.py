"""Observation values. No SDK, I/O or measurement formulas live here."""

from dataclasses import dataclass, fields
from hashlib import blake2b
import math
from time import perf_counter_ns, time_ns
from urllib.parse import urlsplit


@dataclass(frozen=True, slots=True)
class ObservationSettings:
    enabled: bool = False
    poll_seconds: float = 2.0
    page_size: int = 500
    sample_rate: float = 0.01
    slow_seconds: float = 10.0
    slow_spans_per_second: float = 20.0
    host: str = "127.0.0.1"
    port: int = 9464
    otlp_endpoint: str = "http://127.0.0.1:4318/v1/traces"

    @classmethod
    def parse(cls, value: object) -> "ObservationSettings":
        if not isinstance(value, dict):
            raise TypeError("observation must be an object")
        if unknown := set(value) - {f.name for f in fields(cls)}:
            raise ValueError(f"unknown observation settings: {sorted(unknown)}")
        result = cls(**value)
        if type(result.enabled) is not bool:
            raise TypeError("observation.enabled must be boolean")
        for name in ("poll_seconds", "sample_rate", "slow_seconds", "slow_spans_per_second"):
            number = getattr(result, name)
            if type(number) not in (int, float) or not math.isfinite(number):
                raise ValueError(f"observation.{name} must be finite")
        if (result.poll_seconds <= 0 or result.slow_seconds <= 0
                or result.slow_spans_per_second <= 0 or not 0 <= result.sample_rate <= 1):
            raise ValueError("invalid observation interval or sample rate")
        for name, maximum in (("page_size", 5000), ("port", 65535)):
            number = getattr(result, name)
            if type(number) is not int or not 1 <= number <= maximum:
                raise ValueError(f"invalid observation.{name}")
        if not isinstance(result.host, str) or not result.host:
            raise ValueError("observation.host must be nonempty")
        if not isinstance(result.otlp_endpoint, str):
            raise ValueError("observation.otlp_endpoint must be an HTTP URL")
        endpoint = urlsplit(result.otlp_endpoint)
        if (endpoint.scheme not in ("http", "https") or not endpoint.hostname or endpoint.port == 0
                or endpoint.username is not None or endpoint.query or endpoint.fragment):
            raise ValueError("observation.otlp_endpoint must be an HTTP URL without credentials")
        return result


@dataclass(frozen=True, slots=True)
class ClockAnchor:
    monotonic_ns: int
    unix_ns: int
    uncertainty_ns: int

    @classmethod
    def capture(cls) -> "ClockAnchor":
        before = perf_counter_ns()
        wall = time_ns()
        after = perf_counter_ns()
        return cls((before + after) // 2, wall, after - before)

    def unix(self, timestamp_ns: int) -> int:
        return self.unix_ns + timestamp_ns - self.monotonic_ns


@dataclass(frozen=True, slots=True)
class TraceContext:
    trace_id: str
    span_id: str
    parent_span_id: str
    sampled: bool

    @classmethod
    def create(cls, run_id: str, turn_id: str, attempt: int, rate: float, *,
               seed: int, session_ordinal: int, turn_ordinal: int) -> "TraceContext":
        # Length-prefixed run identity prevents ambiguous concatenation; IDs are
        # reproducible across replay, but isolated between Runs.
        identity = f"{len(run_id)}:{run_id}{turn_id}".encode()
        trace = blake2b(identity, digest_size=16).hexdigest()
        parent = blake2b(identity + b":turn", digest_size=8).hexdigest()
        span = blake2b(identity + f":attempt:{attempt}".encode(), digest_size=8).hexdigest()
        sampling = blake2b(f"{seed}:trace:{session_ordinal}:{turn_ordinal}".encode(), digest_size=16)
        return cls(trace, span, parent, int.from_bytes(sampling.digest()) < int(rate * (1 << 128)))

    @property
    def traceparent(self) -> str:
        return f"00-{self.trace_id}-{self.span_id}-{'01' if self.sampled else '00'}"
