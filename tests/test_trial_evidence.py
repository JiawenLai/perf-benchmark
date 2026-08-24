from __future__ import annotations

import sqlite3

from perf_benchmark.results.trial_evidence import _TrialEvidenceReader


class _CountingCursor:
    def __init__(self, cursor: sqlite3.Cursor) -> None:
        self.cursor = cursor
        self.requested_sizes: list[int] = []

    def fetchmany(self, size: int):
        self.requested_sizes.append(size)
        return self.cursor.fetchmany(size)


class _CountingConnection:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection
        self.cursors: list[_CountingCursor] = []

    def execute(self, query: str, params: tuple[object, ...] = ()) -> _CountingCursor:
        cursor = _CountingCursor(self.connection.execute(query, params))
        self.cursors.append(cursor)
        return cursor


def test_trial_evidence_reads_workload_facts_in_configured_batches() -> None:
    connection = sqlite3.connect(":memory:")
    connection.executescript(
        """
        CREATE TABLE logical_requests(
          request_id TEXT, trial_id TEXT, phase TEXT, outcome TEXT,
          terminal_attempt_id TEXT
        );
        CREATE TABLE request_results(
          attempt_id TEXT, started_ns INTEGER, completed_ns INTEGER,
          prompt_tokens INTEGER, completion_tokens INTEGER, cached_tokens INTEGER
        );
        """
    )
    connection.executemany(
        "INSERT INTO logical_requests VALUES (?, 'trial', 'steady', 'success', ?)",
        [(f"request-{index}", f"attempt-{index}") for index in range(5)],
    )
    connection.executemany(
        "INSERT INTO request_results VALUES (?, ?, ?, ?, ?, ?)",
        [(f"attempt-{index}", index, index + 1, index, index + 1, None) for index in range(5)],
    )
    counted = _CountingConnection(connection)

    facts = list(_TrialEvidenceReader(counted, batch_size=2).workload_facts("trial"))

    assert len(facts) == 5
    assert facts[0].started_ns == 0
    assert facts[-1].completion_tokens == 5
    assert counted.cursors[0].requested_sizes == [2, 2, 2, 2]
