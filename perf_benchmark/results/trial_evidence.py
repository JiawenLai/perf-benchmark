from __future__ import annotations

import math
import sqlite3
from collections.abc import Iterator
from typing import NamedTuple

from perf_benchmark.results.models import MetricDistribution


_TrialWorkloadFact = NamedTuple(
    "_TrialWorkloadFact",
    [("started_ns", int), ("completed_ns", int), ("prompt_tokens", int | None),
     ("completion_tokens", int | None), ("cached_tokens", int | None)],
)


class _TrialEvidenceReader:
    def __init__(self, connection: sqlite3.Connection, *, batch_size: int = 512) -> None:
        if batch_size <= 0:
            raise ValueError("Trial evidence batch_size must be positive")
        self._connection = connection
        self._batch_size = batch_size

    def metric_values(self, query: str, params: tuple[object, ...]) -> Iterator[float]:
        for row in self._rows(query, params):
            if row[0] is not None:
                value = float(row[0])
                if math.isfinite(value):
                    yield value

    def distribution(self, query: str, params: tuple[object, ...]) -> MetricDistribution:
        base = (
            f"SELECT value FROM ({query}) WHERE value IS NOT NULL AND value = value "
            "AND value BETWEEN -1.7976931348623157e308 AND 1.7976931348623157e308"
        )
        count, total, squares, minimum, maximum = self._connection.execute(
            "SELECT COUNT(*), SUM(value), SUM(value * value), MIN(value), MAX(value) "
            f"FROM ({base})",
            params,
        ).fetchone()
        count = int(count)
        if not count:
            return MetricDistribution(0, *(None,) * 12)
        percentiles: dict[str, float] = {}
        for name, fraction in (("p1", .01), ("p5", .05), ("p10", .10), ("p50", .50),
                               ("p90", .90), ("p95", .95), ("p99", .99)):
            offset = max(0, math.ceil(count * fraction) - 1)
            value = self._connection.execute(
                f"SELECT value FROM ({base}) ORDER BY value LIMIT 1 OFFSET ?",
                (*params, offset),
            ).fetchone()[0]
            percentiles[name] = float(value)
        trim = int(math.floor(count * .1))
        trimmed = self._connection.execute(
            f"SELECT AVG(value) FROM ({base} ORDER BY value LIMIT ? OFFSET ?)",
            (*params, count - 2 * trim, trim),
        ).fetchone()[0]
        mean = float(total) / count
        variance = (
            max((float(squares) - float(total) ** 2 / count) / (count - 1), 0.0)
            if count >= 2 else None
        )
        return MetricDistribution(
            count, mean, None if variance is None else math.sqrt(variance),
            float(minimum), float(maximum), percentiles["p1"], percentiles["p5"],
            percentiles["p10"], percentiles["p50"], percentiles["p90"],
            percentiles["p95"], percentiles["p99"], None if trimmed is None else float(trimmed),
        )

    def workload_facts(self, trial_id: str) -> Iterator[_TrialWorkloadFact]:
        query = (
            "SELECT attempt.started_ns, attempt.completed_ns, attempt.prompt_tokens, "
            "attempt.completion_tokens, attempt.cached_tokens "
            "FROM logical_requests logical JOIN request_results attempt "
            "ON attempt.attempt_id=logical.terminal_attempt_id "
            "WHERE logical.trial_id=? AND logical.phase!='warmup' "
            "AND logical.outcome='success' ORDER BY attempt.completed_ns"
        )
        for row in self._rows(query, (trial_id,)):
            yield _TrialWorkloadFact(
                int(row[0]), int(row[1]), None if row[2] is None else int(row[2]),
                None if row[3] is None else int(row[3]), None if row[4] is None else int(row[4]),
            )

    def cache_facts(self, trial_id: str) -> Iterator[tuple[str, int | None, int | None]]:
        query = (
            "SELECT turn_id, cached_tokens, prompt_tokens FROM request_results "
            "WHERE trial_id=? AND phase != 'warmup' AND outcome='success' "
            "AND session_id IS NOT NULL AND turn_id IS NOT NULL"
        )
        for row in self._rows(query, (trial_id,)):
            yield str(row[0]), None if row[1] is None else int(row[1]), None if row[2] is None else int(row[2])

    def extra_window_distributions(
        self,
        trial_id: str,
        bounds: tuple[int, int] | None,
    ) -> list[tuple[str, str, tuple[object, ...], int]]:
        boundary = " AND started_ns>=? AND completed_ns<=?" if bounds is not None else ""
        params: tuple[object, ...] = (trial_id, *(bounds or ()))
        request_base = " FROM request_results WHERE trial_id=? AND phase!='warmup' AND outcome='success'" + boundary
        request_eligible = int(self._connection.execute("SELECT COUNT(*)" + request_base, params).fetchone()[0])
        first = int(self._connection.execute("SELECT COUNT(*)" + request_base + " AND session_id IS NOT NULL AND turn_id LIKE '%-turn-0'", params).fetchone()[0])
        subsequent = int(self._connection.execute("SELECT COUNT(*)" + request_base + " AND session_id IS NOT NULL AND turn_id NOT LIKE '%-turn-0'", params).fetchone()[0])
        session_base = " FROM session_results WHERE trial_id=? AND phase!='warmup' AND outcome='success' AND completed_ns IS NOT NULL" + boundary
        session_eligible = int(self._connection.execute("SELECT COUNT(*)" + session_base, params).fetchone()[0])
        return [
            ("input_tokens", "SELECT prompt_tokens AS value" + request_base, params, request_eligible),
            ("output_tokens", "SELECT completion_tokens AS value" + request_base, params, request_eligible),
            ("session_turns", "SELECT turns_completed AS value" + session_base, params, session_eligible),
            ("session_first_turn_ttft", "SELECT (first_output_ns-started_ns)/1000000.0 AS value" + request_base + " AND session_id IS NOT NULL AND turn_id LIKE '%-turn-0' AND first_output_ns IS NOT NULL", params, first),
            ("session_subsequent_turn_ttft", "SELECT (first_output_ns-started_ns)/1000000.0 AS value" + request_base + " AND session_id IS NOT NULL AND turn_id NOT LIKE '%-turn-0' AND first_output_ns IS NOT NULL", params, subsequent),
        ]

    def _rows(self, query: str, params: tuple[object, ...]) -> Iterator[tuple[object, ...]]:
        cursor = self._connection.execute(query, params)
        while batch := cursor.fetchmany(self._batch_size):
            yield from batch
