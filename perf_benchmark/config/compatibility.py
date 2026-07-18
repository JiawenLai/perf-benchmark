from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path


_REQUEST_FIELDS = (
    "source_request_id",
    "outcome",
    "prompt_tokens",
    "completion_tokens",
    "error_code",
)


@dataclass(frozen=True, slots=True)
class CompatibilityComparison:
    legacy_mode: str
    matched: bool
    compared_requests: int
    mismatches: tuple[str, ...]


def verify_legacy_fixture(
    fixture: str | Path,
    database: str | Path,
    trial_id: str,
    *,
    max_mismatches: int = 20,
    fetch_batch_size: int = 1000,
) -> CompatibilityComparison:
    if max_mismatches <= 0 or fetch_batch_size <= 0:
        raise ValueError("comparison limits must be positive")
    expected = _load_fixture(Path(fixture))
    expected_requests = expected.get("requests")
    if not isinstance(expected_requests, list):
        raise ValueError("legacy fixture requests must be a list")
    mismatches: list[str] = []
    compared = 0
    with sqlite3.connect(database) as connection:
        trial = connection.execute(
            "SELECT workload_kind, summary_json FROM trials WHERE trial_id=?",
            (trial_id,),
        ).fetchone()
        if trial is None:
            raise KeyError(f"trial not found: {trial_id}")
        _compare_value(
            "workload_kind",
            expected.get("workload_kind"),
            trial[0],
            mismatches,
            max_mismatches,
        )
        rows = connection.execute(
            "SELECT source_request_id, outcome, prompt_tokens, completion_tokens, "
            "error_code FROM request_results WHERE trial_id=? "
            "ORDER BY source_request_id",
            (trial_id,),
        )
        expected_iter = iter(expected_requests)
        while batch := rows.fetchmany(fetch_batch_size):
            for actual_row in batch:
                expected_row = next(expected_iter, None)
                if expected_row is None:
                    _append(mismatches, "unexpected additional request", max_mismatches)
                    continue
                if not isinstance(expected_row, dict):
                    raise ValueError("legacy fixture request entries must be objects")
                compared += 1
                for field, actual_value in zip(_REQUEST_FIELDS, actual_row):
                    if expected_row.get(field) != actual_value:
                        _append(
                            mismatches,
                            f"{expected_row.get('source_request_id', compared)}.{field}: "
                            f"expected {expected_row.get(field)!r}, got {actual_value!r}",
                            max_mismatches,
                        )
                        break
        missing = sum(1 for _ in expected_iter)
        if missing:
            _append(mismatches, f"missing {missing} expected requests", max_mismatches)
        actual_summary = json.loads(trial[1] or "{}")
        expected_summary = expected.get("summary", {})
        if not isinstance(expected_summary, dict):
            raise ValueError("legacy fixture summary must be an object")
        for field, expected_value in expected_summary.items():
            if actual_summary.get(field) != expected_value:
                _append(
                    mismatches,
                    f"summary.{field}: expected {expected_value!r}, "
                    f"got {actual_summary.get(field)!r}",
                    max_mismatches,
                )
                break
    return CompatibilityComparison(
        str(expected.get("legacy_mode", "unknown")),
        not mismatches,
        compared,
        tuple(mismatches),
    )


def _load_fixture(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as stream:
        value = json.load(stream)
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise ValueError("unsupported legacy fixture schema")
    return value


def _compare_value(name, expected, actual, mismatches, limit) -> None:
    if expected != actual:
        _append(
            mismatches,
            f"{name}: expected {expected!r}, got {actual!r}",
            limit,
        )


def _append(items: list[str], message: str, limit: int) -> None:
    if len(items) < limit:
        items.append(message)
