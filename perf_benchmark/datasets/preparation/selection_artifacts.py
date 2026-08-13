# Persistence helpers for frozen Selection artifacts.

from __future__ import annotations

import hashlib
from typing import Any

def selection_digest(connection: Any, selection_id: str) -> tuple[int, str]:
    digest = hashlib.sha256()
    count = 0
    rows = connection.execute(
        "SELECT unit_id FROM selection_items WHERE selection_id = ? ORDER BY rank",
        (selection_id,),
    )
    while batch := rows.fetchmany(512):
        for (unit_id,) in batch:
            digest.update(str(unit_id).encode())
            digest.update(b"\0")
            count += 1
    return count, digest.hexdigest()


def selection_artifact_name(run_id: str) -> str:
    return hashlib.sha256(run_id.encode()).hexdigest()[:20]
