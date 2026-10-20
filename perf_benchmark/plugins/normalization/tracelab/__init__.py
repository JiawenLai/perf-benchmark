"""Normalize TraceLab v0.0.2 rounds for length- and timeline-approximate replay.

Rows contain token counts and timing events, not prompt text. Claude and Codex
share one schema; only Claude rows have ``project``, and only Codex rows have
``turn_id``. ``claude_cache_*`` and ``reasoning_output_tokens`` may be null.
Claude generation events use ``text``; Codex accounting events use
``usage_report``. Cache counts stay in metadata.
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from perf_benchmark.pipeline.contracts.normalization import (
    RecordNormalizationPlugin,
    TurnDraft,
    fixed_tokens,
    parse_created,
    parse_record_settings,
    required_text,
)
from perf_benchmark.plugins import register_plugin

_REVISION = "v0.0.2"
_PROVIDERS = frozenset({"claude", "codex"})
# Epoch milliseconds stay below this, so round_index remains the primary order.
_ROUND_MS = 10_000_000_000_000
_CACHE_FIELDS = (
    "prefix_tokens",
    "newly_append_tokens",
    "claude_uncached_input_tokens",
    "claude_cache_creation_input_tokens",
    "claude_cache_read_input_tokens",
)
_NULLABLE_COUNTS = frozenset({
    "claude_uncached_input_tokens",
    "claude_cache_creation_input_tokens",
    "claude_cache_read_input_tokens",
    "reasoning_output_tokens",
})


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(settings, plugin="tracelab", extra=("revision",))
    revision = parsed.get("revision", _REVISION)
    if revision != _REVISION:
        raise ValueError("tracelab revision must be v0.0.2")
    parsed["revision"] = revision
    return parsed


@register_plugin(
    stage="normalization",
    name="tracelab",
    description="Normalize TraceLab v0.0.2 length and timeline rounds",
    settings_parser=parse_settings,
)
class TraceLabNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        del source_order
        provider = required_text(record, "provider")
        if provider not in _PROVIDERS:
            raise ValueError("provider must be claude or codex")
        session_id = required_text(record, "session_id")
        round_id = required_text(record, "round_id")
        round_index = _required_count(record, "round_index", allow_zero=True)
        model = required_text(record, "model")
        input_tokens = _required_count(record, "input_tokens_total", allow_zero=False)
        output_tokens = _required_count(record, "output_tokens", allow_zero=False)
        created = _round_time(provider, record.get("timing_events"))
        trace_key = record.get("trace_key")
        if trace_key is None:
            trace_key = f"{provider}:{session_id}:{round_id}"
        elif not isinstance(trace_key, str) or not trace_key:
            raise ValueError("trace_key must be non-empty text")
        project = _optional_text(record, "project")
        provider_turn_id = _optional_text(record, "turn_id")
        reasoning = _optional_count(record, "reasoning_output_tokens")
        metadata: dict[str, Any] = {
            "dataset": "tracelab",
            "revision": self.settings["revision"],
            "provider": provider,
            "model": model,
            "round_id": round_id,
            "round_index": round_index,
            "project": project,
            "provider_turn_id": provider_turn_id,
            "reasoning_output_tokens": reasoning,
            "source_time_basis": "utc",
            "dataset_output_policy": "fixed",
            "replay": "length_timeline_approximate",
        }
        for name in _CACHE_FIELDS:
            metadata[name] = _cache_count(record, name)
        yield TurnDraft(
            session_id,
            trace_key,
            _order_key(round_index, created),
            {"messages": [{"role": "user", "content": "length-approximate"}]},
            fixed_tokens(input_tokens),
            fixed_tokens(output_tokens),
            created_at=created,
            metadata=metadata,
            requested_output_tokens=output_tokens,
        )


def _round_time(provider: str, events: object) -> datetime:
    if not isinstance(events, list) or not events:
        raise ValueError("timing_events must be a non-empty list")
    marker = "text" if provider == "claude" else "usage_report"
    parsed: list[datetime] = []
    preferred: list[datetime] = []
    for event in events:
        if not isinstance(event, Mapping):
            raise ValueError("timing_events must contain objects")
        event_type = event.get("event_type")
        if event_type is not None and (not isinstance(event_type, str) or not event_type):
            raise ValueError("event_type must be non-empty text")
        timestamp = event.get("timestamp")
        if timestamp is None:
            continue
        created = parse_created(timestamp)
        parsed.append(created)
        if event_type == marker:
            preferred.append(created)
    if not parsed:
        raise ValueError("timing_events must include a timestamp")
    return min(preferred or parsed)


def _order_key(round_index: int, created: datetime) -> int:
    epoch_ms = int(created.timestamp() * 1000)
    if epoch_ms < 0:
        raise ValueError("time must not precede the Unix epoch")
    order_key = round_index * _ROUND_MS + epoch_ms
    if order_key > 2**63 - 1:
        raise ValueError("round_index and time do not fit in turn_order_key")
    return order_key


def _required_count(record: Mapping[str, Any], name: str, *, allow_zero: bool) -> int:
    if name not in record or record[name] is None:
        raise ValueError(f"{name} is required")
    return _count(record[name], name, allow_zero=allow_zero)


def _cache_count(record: Mapping[str, Any], name: str) -> int | None:
    if name in _NULLABLE_COUNTS:
        return _optional_count(record, name)
    return _required_count(record, name, allow_zero=True)


def _optional_count(record: Mapping[str, Any], name: str) -> int | None:
    if name not in record or record[name] is None:
        return None
    return _count(record[name], name, allow_zero=True)


def _count(value: object, name: str, *, allow_zero: bool) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < 0
        or (not allow_zero and value == 0)
    ):
        bound = "non-negative" if allow_zero else "positive"
        raise ValueError(f"{name} must be a {bound} integer")
    return value


def _optional_text(record: Mapping[str, Any], name: str) -> str | None:
    if name not in record or record[name] is None:
        return None
    value = record[name]
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be non-empty text")
    return value


__all__ = ["TraceLabNormalization", "parse_settings"]
