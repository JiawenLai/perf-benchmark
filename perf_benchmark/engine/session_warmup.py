from __future__ import annotations
import sqlite3
from pathlib import Path
from typing import Protocol
from perf_benchmark.core.events import (
    EventEnvelope,
    RequestCompleted,
    SessionCompleted,
    SessionFailed,
    SessionStarted,
    RunPhase,
)
class FirstTurnStateSource(Protocol):
    def load(self, unit_id: str) -> str: ...
class FirstTurnStateStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        _unlink_sqlite(self.path)
        self.connection = sqlite3.connect(self.path)
        self.connection.execute(
            "CREATE TABLE first_turn_state (unit_id TEXT PRIMARY KEY, output TEXT NOT NULL)"
        )
        self._active: dict[str, str] = {}
    def capture(self, event: EventEnvelope) -> None:
        if event.phase is not RunPhase.WARMUP:
            return
        payload = event.payload
        if isinstance(payload, SessionStarted):
            self._active[payload.session_id] = payload.source_unit_id
        elif isinstance(payload, RequestCompleted):
            session_id = payload.result.spec.session_id
            if session_id is None or session_id not in self._active:
                raise RuntimeError("warmup request has no active session")
            self.connection.execute(
                "INSERT INTO first_turn_state(unit_id, output) VALUES (?, ?)",
                (self._active[session_id], payload.result.generated_text),
            )
        elif isinstance(payload, (SessionCompleted, SessionFailed)):
            self._active.pop(payload.session_id, None)
    def finish(self) -> None:
        self.connection.commit()
        if self._active:
            raise RuntimeError("warmup ended with active sessions")
    def load(self, unit_id: str) -> str:
        row = self.connection.execute(
            "SELECT output FROM first_turn_state WHERE unit_id=?", (unit_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"first-turn warmup state not found: {unit_id}")
        return row[0]
    def close(self) -> None:
        self.connection.close()
        _unlink_sqlite(self.path)
def _unlink_sqlite(path: Path) -> None:
    for suffix in ("", "-journal", "-wal", "-shm"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)
