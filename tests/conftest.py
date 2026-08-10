from __future__ import annotations

import json
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import current_thread
from typing import Iterable

import pytest


class FeedResourceTracker:
    def __init__(self) -> None:
        self.connection_closes: list[int] = []
        self.executors: list[ThreadPoolExecutor] = []
        self.executor_shutdowns: dict[int, list[bool]] = {}

    def assert_released_once(self, expected: int) -> None:
        assert len(self.connection_closes) == expected
        assert self.connection_closes == [1] * expected
        assert len(self.executors) == expected
        assert [self.executor_shutdowns[id(item)] for item in self.executors] == [
            [True]
        ] * expected


class _TrackedConnection:
    def __init__(self, connection, tracker: FeedResourceTracker) -> None:
        self._connection, self._tracker = connection, tracker
        self._tracker_index = len(tracker.connection_closes)
        tracker.connection_closes.append(0)

    @property
    def row_factory(self):
        return self._connection.row_factory

    @row_factory.setter
    def row_factory(self, value) -> None:
        self._connection.row_factory = value

    def execute(self, *args, **kwargs):
        return self._connection.execute(*args, **kwargs)

    def close(self) -> None:
        self._tracker.connection_closes[self._tracker_index] += 1
        self._connection.close()


@pytest.fixture
def write_jsonl(tmp_path: Path):
    def _write(name: str, rows: Iterable[object]) -> Path:
        path = tmp_path / name
        conversation_ordinals: dict[str, int] = {}
        with path.open("w", encoding="utf-8") as stream:
            for index, row in enumerate(rows):
                if (
                    isinstance(row, dict)
                    and isinstance(row.get("messages"), list)
                    and not {"usage", "token_name", "created"}.intersection(row)
                ):
                    row = dict(row)
                    row.update(
                        usage={"prompt_tokens": 1, "completion_tokens": 1},
                        token_name="test-user",
                        created=datetime.fromtimestamp(index, tz=timezone.utc).isoformat(),
                    )
                    conversation = row.get("conversation_id")
                    if isinstance(conversation, str):
                        ordinal = conversation_ordinals.get(conversation, 0)
                        row.setdefault("sequence", ordinal)
                        conversation_ordinals[conversation] = ordinal + 1
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        return path

    return _write


@pytest.fixture
def feed_resource_tracker(monkeypatch) -> FeedResourceTracker:
    import perf_benchmark.application.workload_feed as feed_module

    tracker = FeedResourceTracker()
    connect = feed_module.sqlite3.connect

    class TrackedExecutor(ThreadPoolExecutor):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            tracker.executors.append(self)
            tracker.executor_shutdowns[id(self)] = []

        def shutdown(self, wait=True, *, cancel_futures=False) -> None:
            super().shutdown(wait=wait, cancel_futures=cancel_futures)
            tracker.executor_shutdowns[id(self)].append(wait)

    def tracked_connect(*args, **kwargs):
        connection = connect(*args, **kwargs)
        if current_thread().name.startswith("prepared-feed"):
            return _TrackedConnection(connection, tracker)
        return connection

    monkeypatch.setattr(feed_module, "ThreadPoolExecutor", TrackedExecutor)
    monkeypatch.setattr(feed_module.sqlite3, "connect", tracked_connect)
    return tracker


@pytest.fixture
def openai_rows() -> list[dict]:
    return [
        {
            "id": "req-1",
            "token_name": "user-a",
            "created": "1970-01-01T00:16:40+00:00",
            "messages": [{"role": "user", "content": "one"}],
            "usage": {"prompt_tokens": 4, "completion_tokens": 2},
        },
        {
            "id": "req-2",
            "token_name": "user-a",
            "created": "1970-01-01T00:16:42+00:00",
            "messages": [{"role": "user", "content": "two"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3},
        },
        {
            "id": "req-3",
            "token_name": "user-b",
            "created": "1970-01-01T00:16:41+00:00",
            "messages": [{"role": "user", "content": "three"}],
            "usage": {"prompt_tokens": 6, "completion_tokens": 4},
        },
    ]
