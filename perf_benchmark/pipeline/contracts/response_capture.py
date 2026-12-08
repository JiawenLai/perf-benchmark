"""Nonblocking transfer of an independently owned native answer handle."""
from __future__ import annotations

from typing import Protocol, TYPE_CHECKING

if TYPE_CHECKING:
    from perf_benchmark._native import QualityBody, QualityBudget


class QualityCapture(Protocol):
    native_budget: QualityBudget

    def offer(self, trial_id: str, session_id: str, turn_id: str, attempt_no: int, *,
              handle: QualityBody | None, complete: bool, reason: str | None,
              finish_reason: str | None = None, output_kind: str | None = None) -> str | None:
        """Take ownership without waiting, reading, encoding or checking the body.

        Implementations absorb their own overload/failure and release rejected handles.
        Return an optional skip reason to record with the Attempt for Inspector.
        Only the dedicated sender thread may call read_chunk (at most 64 KiB).
        """
        ...
