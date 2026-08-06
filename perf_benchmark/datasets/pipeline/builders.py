from __future__ import annotations
import hashlib
import json
import sqlite3
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class IndependentRequestBuilder:
    batch_rows: int = 500
    batch_bytes: int = 12 * 1024 * 1024
    name = "independent-request"
    version = "1"

    def __post_init__(self) -> None:
        if self.batch_rows <= 0 or self.batch_bytes <= 0:
            raise ValueError("independent builder batch limits must be positive")

    def fingerprint(self) -> dict[str, object]:
        return {"batch_rows": self.batch_rows, "batch_bytes": self.batch_bytes}

    def append_normalized_batch(
        self,
        prepared: sqlite3.Connection,
        batch,
        source_rank_offset: int,
    ) -> int:
        columns = {name: batch.column(name) for name in batch.schema.names}
        source_ordinals = columns.get("source_ordinal")

        def rows():
            for index in range(batch.num_rows):
                def value(name):
                    return columns[name][index].as_py()

                user_key = value("user_key")
                yield (
                    (
                        source_rank_offset + index + 1
                        if source_ordinals is None
                        else source_ordinals[index].as_py() + 1
                    ),
                    value("source_request_id"),
                    "request",
                    user_key,
                    user_key,
                    value("created_ns"),
                    value("input_tokens"),
                    value("output_tokens"),
                    0,
                    value("request_json"),
                    value("metadata_json"),
                )

        _insert_units(prepared, rows())
        return batch.num_rows

    def build(self, staging: sqlite3.Connection, prepared: sqlite3.Connection) -> int:
        rows = staging.execute(
            "SELECT row_id, source_request_id, user_key, created_ns, input_tokens, "
            "output_tokens, request_json, metadata_json "
            "FROM normalized_requests ORDER BY row_id"
        )
        count = 0
        batch: list[tuple] = []
        batch_bytes = 0
        for row in rows:
            request_json = row["request_json"]
            metadata_json = row["metadata_json"]
            batch.append(
                (
                    row["row_id"],
                    row["source_request_id"],
                    "request",
                    row["user_key"],
                    row["user_key"],
                    row["created_ns"],
                    row["input_tokens"],
                    row["output_tokens"],
                    0,
                    request_json,
                    metadata_json,
                )
            )
            count += 1
            batch_bytes += len(request_json) + len(metadata_json)
            if len(batch) >= self.batch_rows or batch_bytes >= self.batch_bytes:
                _insert_units(prepared, batch)
                batch.clear()
                batch_bytes = 0
        if batch:
            _insert_units(prepared, batch)
        prepared.commit()
        return count


@dataclass(frozen=True, slots=True)
class ConversationTraceBuilder:
    allow_user_key_fallback: bool = False
    idle_gap_seconds: float | None = None
    name = "conversation-trace"
    version = "1"
    records_external_sort = True

    def __post_init__(self) -> None:
        if self.idle_gap_seconds is not None and self.idle_gap_seconds < 0:
            raise ValueError("idle_gap_seconds must not be negative")

    def fingerprint(self) -> dict[str, object]:
        return {
            "allow_user_key_fallback": self.allow_user_key_fallback,
            "idle_gap_seconds": self.idle_gap_seconds,
        }

    def build(self, staging: sqlite3.Connection, prepared: sqlite3.Connection) -> int:
        fallback_clause = "OR user_key IS NOT NULL" if self.allow_user_key_fallback else ""
        rows = staging.execute(
            f"""
            SELECT *,
              CASE
                WHEN conversation_key IS NOT NULL THEN 'c:' || conversation_key
                ELSE 'u:' || user_key
              END AS partition_key,
              CASE
                WHEN conversation_key IS NOT NULL THEN conversation_key
                ELSE user_key
              END AS effective_group,
              CASE WHEN conversation_key IS NOT NULL THEN 1 ELSE 0 END AS explicit_group
            FROM normalized_requests
            WHERE conversation_key IS NOT NULL {fallback_clause}
            ORDER BY partition_key, created_ns, stable_sequence, source_request_id
            """
        )
        unit_count = 0
        current_partition: str | None = None
        current_unit: str | None = None
        current_turns = 0
        previous_created_ns: int | None = None
        idle_gap_ns = (
            None if self.idle_gap_seconds is None else int(self.idle_gap_seconds * 1_000_000_000)
        )

        def close_current() -> None:
            if current_unit is not None:
                prepared.execute(
                    "UPDATE workload_units SET turn_count = ? WHERE unit_id = ?",
                    (current_turns, current_unit),
                )

        for row in rows:
            partition = row["partition_key"]
            created_ns = row["created_ns"]
            split_idle = (
                not row["explicit_group"]
                and current_partition == partition
                and idle_gap_ns is not None
                and previous_created_ns is not None
                and created_ns is not None
                and created_ns - previous_created_ns >= idle_gap_ns
            )
            if partition != current_partition or split_idle:
                close_current()
                current_partition = partition
                current_turns = 0
                current_unit = _session_id(partition, row["source_request_id"])
                prepared.execute(
                    """
                    INSERT INTO workload_units(
                      source_rank, unit_id, kind, group_key, user_key,
                      historical_start_ns, input_tokens, output_tokens,
                      turn_count, request_json, metadata_json
                    ) VALUES (?, ?, 'conversation', ?, ?, ?, NULL, NULL, 0, NULL, ?)
                    """,
                    (
                        row["row_id"],
                        current_unit,
                        row["effective_group"],
                        row["user_key"],
                        created_ns,
                        json.dumps({"partition": partition}, separators=(",", ":")),
                    ),
                )
                unit_count += 1
            prepared.execute(
                """
                INSERT INTO workload_turns(
                  unit_id, ordinal, turn_id, source_request_id,
                  created_ns, completed_ns, input_tokens, output_tokens,
                  request_json, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    current_unit,
                    current_turns,
                    row["source_request_id"],
                    row["source_request_id"],
                    created_ns,
                    row["completed_ns"],
                    row["input_tokens"],
                    row["output_tokens"],
                    row["request_json"],
                    row["metadata_json"],
                ),
            )
            current_turns += 1
            previous_created_ns = created_ns
        close_current()
        prepared.commit()
        return unit_count


def _insert_units(connection: sqlite3.Connection, rows) -> None:
    connection.executemany(
        """
        INSERT INTO workload_units(
          source_rank, unit_id, kind, group_key, user_key,
          historical_start_ns, input_tokens, output_tokens,
          turn_count, request_json, metadata_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )


def _session_id(partition: str, first_request_id: str) -> str:
    digest = hashlib.sha256(f"{partition}\0{first_request_id}".encode()).hexdigest()[:24]
    return f"session-{digest}"
