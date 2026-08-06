from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Iterator


def iter_disk_sorted_files(
    root: Path,
    *,
    recursive: bool = False,
    numeric_names: bool = False,
    suffixes: set[str] | None = None,
) -> Iterator[Path]:
    # Yield a deterministic file order without retaining all paths in memory.
    accepted = None if suffixes is None else frozenset(item.lower() for item in suffixes)
    with TemporaryDirectory(prefix="perf-path-index-") as temporary:
        connection = sqlite3.connect(Path(temporary) / "files.db")
        try:
            connection.execute("PRAGMA journal_mode=OFF")
            connection.execute(
                "CREATE TABLE files (kind INTEGER, digits INTEGER, number TEXT, relative TEXT PRIMARY KEY)"
            )
            for file in _scan_files(root, recursive):
                if accepted is not None and file.suffix.lower() not in accepted:
                    continue
                relative = file.relative_to(root).as_posix()
                kind, digits, number = _numeric_key(file.name) if numeric_names else (0, 0, "")
                connection.execute(
                    "INSERT INTO files VALUES (?, ?, ?, ?)",
                    (kind, digits, number, relative),
                )
            for (relative,) in connection.execute(
                "SELECT relative FROM files ORDER BY kind, digits, number, relative"
            ):
                yield root / relative
        finally:
            connection.close()


def iter_files(root: Path, *, recursive: bool = False) -> Iterator[Path]:
    """Yield discovered files without imposing semantic order."""

    yield from _scan_files(root, recursive)


def _scan_files(root: Path, recursive: bool) -> Iterator[Path]:
    with os.scandir(root) as entries:
        for entry in entries:
            if entry.is_file():
                yield Path(entry.path)
            elif recursive and entry.is_dir(follow_symlinks=False):
                yield from _scan_files(Path(entry.path), True)


def _numeric_key(name: str) -> tuple[int, int, str]:
    runs = re.findall(r"\d+", Path(name).stem)
    if not runs:
        return (1, 0, "")
    number = str(int(max(runs, key=len)))
    return (0, len(number), number)
