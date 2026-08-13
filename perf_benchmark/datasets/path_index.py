from __future__ import annotations

import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Iterator

import duckdb


def iter_disk_sorted_files(
    root: Path,
    *,
    recursive: bool = False,
    numeric_names: bool = True,
    suffixes: set[str] | None = None,
    scratch_dir: Path | None = None,
) -> Iterator[Path]:
    accepted = None if suffixes is None else frozenset(item.lower() for item in suffixes)
    directory = None if scratch_dir is None else Path(scratch_dir).resolve()
    if directory is not None:
        directory.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix="perf-path-index-", dir=directory))
    connection = None
    try:
        connection = duckdb.connect(str(temporary / "files.duckdb"))
        connection.execute("SET preserve_insertion_order=false")
        connection.execute(
            "CREATE TABLE files (kind INTEGER, digits INTEGER, number VARCHAR, relative VARCHAR PRIMARY KEY)"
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
        reader = connection.execute(
            "SELECT relative FROM files ORDER BY kind, digits, number, relative"
        ).to_arrow_reader(1024)
        for batch in reader:
            for value in batch.column("relative"):
                yield root / str(value.as_py())
    finally:
        try:
            if connection is not None:
                connection.close()
        finally:
            shutil.rmtree(temporary, ignore_errors=True)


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
