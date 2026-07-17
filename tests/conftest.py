from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

import pytest


@pytest.fixture
def write_jsonl(tmp_path: Path):
    def _write(name: str, rows: Iterable[object]) -> Path:
        path = tmp_path / name
        with path.open("w", encoding="utf-8") as stream:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        return path

    return _write


@pytest.fixture
def openai_rows() -> list[dict]:
    return [
        {
            "id": "req-1",
            "token_name": "user-a",
            "created": 1000,
            "request_body": {
                "messages": [{"role": "user", "content": "one"}],
            },
            "usage": {"prompt_tokens": 4, "completion_tokens": 2},
        },
        {
            "id": "req-2",
            "token_name": "user-a",
            "created": 1002,
            "request_body": {
                "messages": [{"role": "user", "content": "two"}],
            },
            "usage": {"prompt_tokens": 5, "completion_tokens": 3},
        },
        {
            "id": "req-3",
            "token_name": "user-b",
            "created": 1001,
            "request_body": {
                "messages": [{"role": "user", "content": "three"}],
            },
            "usage": {"prompt_tokens": 6, "completion_tokens": 4},
        },
    ]

