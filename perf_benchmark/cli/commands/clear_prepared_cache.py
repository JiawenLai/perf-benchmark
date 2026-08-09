from __future__ import annotations

import json
import shutil
from pathlib import Path

from perf_benchmark.datasets.preparation.cache import PreparedDatasetCache


def add_clear_prepared_cache_arguments(subparsers) -> None:
    parser = subparsers.add_parser(
        "clear-prepared-cache", help="clear reusable Prepared Dataset artifacts"
    )
    parser.add_argument("--work-dir", required=True, metavar="PATH")


def run_clear_prepared_cache(args) -> int:
    work_dir = Path(args.work_dir).expanduser().resolve()
    removed = PreparedDatasetCache(work_dir / "cache").cleanup()
    removed += _clear_legacy_prepared_artifacts(work_dir)
    print(json.dumps({"work_dir": str(work_dir), "removed": removed}))
    return 0


def _clear_legacy_prepared_artifacts(work_dir: Path) -> int:
    if not work_dir.is_dir():
        return 0
    entries = tuple(work_dir.glob("prepared-*.db*"))
    for entry in entries:
        entry.unlink(missing_ok=True)
    media = tuple(work_dir.glob("prepared-*.media"))
    for entry in media:
        shutil.rmtree(entry, ignore_errors=True)
    return len(entries) + len(media)
