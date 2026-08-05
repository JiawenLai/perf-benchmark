from __future__ import annotations

from collections.abc import Iterable

from perf_benchmark.results.schema import canonical_json


def stream_json_array_outbox(
    connection,
    run_id: str,
    kinds: tuple[str, ...],
    payload: dict[str, object],
    facts: Iterable[dict[str, object]],
    *,
    max_facts: int,
    max_bytes: int,
    chunk_bytes: int,
) -> None:
    base_json = canonical_json(payload)
    prefix, marker, suffix = base_json.partition('"sweep_points":null')
    if not marker:
        raise RuntimeError("remote projection Sweep Point marker is missing")
    prefix += '"sweep_points":['
    outbox_ids = []
    for kind in kinds:
        cursor = connection.execute(
            "INSERT INTO result_outbox(run_id, kind, payload_json) VALUES (?, ?, ?) "
            "ON CONFLICT(run_id, kind) DO NOTHING",
            (run_id, kind, prefix),
        )
        if cursor.rowcount:
            outbox_ids.append(cursor.lastrowid)
    count, size, parts, buffered = 0, 2, [], 0
    for fact in facts:
        encoded = canonical_json(fact)
        separator = "," if count else ""
        count += 1
        fact_bytes = len(encoded.encode("utf-8")) + len(separator)
        size += fact_bytes
        if count > max_facts or size > max_bytes:
            raise ValueError(
                "remote Sweep Point projection exceeds its bounded payload envelope: "
                f"facts={count}/{max_facts}, bytes={size}/{max_bytes}"
            )
        parts.extend((separator, encoded))
        buffered += fact_bytes
        if buffered >= chunk_bytes:
            _append(connection, outbox_ids, "".join(parts))
            parts, buffered = [], 0
    _append(connection, outbox_ids, "".join((*parts, "]", suffix)))


def _append(connection, outbox_ids: list[int], chunk: str) -> None:
    for outbox_id in outbox_ids:
        connection.execute(
            "UPDATE result_outbox SET payload_json=payload_json || ? WHERE outbox_id=?",
            (chunk, outbox_id),
        )
