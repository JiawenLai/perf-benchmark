from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import resource
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

from perf_benchmark.application.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.application.selection_assembly import configured_selection_assembly
from perf_benchmark.config import DatasetConfig, FixedConcurrencyConfig, SelectionConfigModel
from perf_benchmark.core.models import FeedPlan
from perf_benchmark.datasets.pipeline.feed import SqliteWorkloadFeed


def rss_high_water_bytes() -> int:
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return value if sys.platform == "darwin" else value * 1024


def current_rss_bytes() -> int:
    cgroup_current = Path("/sys/fs/cgroup/memory.current")
    if cgroup_current.is_file():
        return int(cgroup_current.read_text().strip())
    output = subprocess.check_output(
        ("ps", "-o", "rss=", "-p", str(os.getpid())), text=True
    )
    return int(output.strip()) * 1024


def cgroup_peak_bytes() -> int | None:
    path = Path("/sys/fs/cgroup/memory.peak")
    return int(path.read_text().strip()) if path.is_file() else None


def stable_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def schema_hash(database: Path) -> str:
    with sqlite3.connect(database) as connection:
        rows = connection.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        ).fetchall()
    return hashlib.sha256(stable_json(rows).encode()).hexdigest()


async def consume(selection) -> tuple[int, str, object]:
    feed = SqliteWorkloadFeed(
        selection,
        FeedPlan(max_units=256, max_bytes=4 * 1024 * 1024),
    )
    digest = hashlib.sha256()
    count = 0
    try:
        await feed.prime()
        units = await feed.fetch_units_async()
        for unit in units:
            digest.update(unit.unit_id.encode())
            digest.update(b"\0")
            count += 1
        return count, digest.hexdigest(), feed.diagnostics
    finally:
        await feed.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("work_dir", type=Path)
    args = parser.parse_args()
    shutil.rmtree(args.work_dir, ignore_errors=True)
    args.work_dir.mkdir(parents=True)

    started = time.perf_counter()
    dataset = DatasetConfig(
        path=args.source,
        format="json",
        normalizer={"kind": "openai-messages"},
        work_dir=args.work_dir / "prepared",
        cache_policy="run-scoped",
        ingest_batch_bytes=12 * 1024 * 1024,
        prefetch_mb=4,
    )
    workload = FixedConcurrencyConfig(concurrency=1)

    prepare_started = time.perf_counter()
    with PreparedDatasetScope.acquire(dataset, workload) as prepared:
        prepare_elapsed = time.perf_counter() - prepare_started
        prepare_diagnostics = prepared.manifest.diagnostics
        print(
            stable_json(
                {
                    "stage": "prepare",
                    "elapsed_s": prepare_elapsed,
                    "rss_high_water_bytes": rss_high_water_bytes(),
                    "current_rss_bytes": current_rss_bytes(),
                    "hash_duration_s": prepare_diagnostics.hash_duration_s,
                    "ingest_duration_s": prepare_diagnostics.ingest_duration_s,
                    "hash_concurrency": prepare_diagnostics.hash_concurrency,
                    "load_concurrency": prepare_diagnostics.load_concurrency,
                    "source_bytes": prepare_diagnostics.source_bytes,
                }
            ),
            flush=True,
        )

        selection_started = time.perf_counter()
        selection = configured_selection_assembly(
            args.work_dir / "selection", SelectionConfigModel()
        ).apply(prepared, run_id="swe-bench-acceptance")
        selection_elapsed = time.perf_counter() - selection_started
        print(
            stable_json(
                {
                    "stage": "selection",
                    "elapsed_s": selection_elapsed,
                    "rss_high_water_bytes": rss_high_water_bytes(),
                    "current_rss_bytes": current_rss_bytes(),
                }
            ),
            flush=True,
        )

        feed_started = time.perf_counter()
        fed_count, feed_unit_hash, feed_diagnostics = asyncio.run(consume(selection))
        feed_elapsed = time.perf_counter() - feed_started
        diagnostics = prepared.manifest.diagnostics
        result = {
            "stage": "complete",
            "elapsed_s": time.perf_counter() - started,
            "prepare_elapsed_s": prepare_elapsed,
            "selection_elapsed_s": selection_elapsed,
            "feed_elapsed_s": feed_elapsed,
            "rss_high_water_bytes": rss_high_water_bytes(),
            "current_rss_bytes": current_rss_bytes(),
            "cgroup_peak_bytes": cgroup_peak_bytes(),
            "pipeline_rss_high_water_bytes": diagnostics.process_rss_high_water_bytes,
            "source_hash": prepared.manifest.source_hash,
            "selection_hash": selection.manifest.selected_ids_hash,
            "feed_unit_hash": feed_unit_hash,
            "schema_hash": schema_hash(Path(prepared.store_uri)),
            "source_provenance": dict(prepared.manifest.source_provenance),
            "raw_count": prepared.manifest.raw_count,
            "normalized_count": prepared.manifest.normalized_count,
            "unit_count": prepared.manifest.unit_count,
            "selected_count": selection.manifest.selected_count,
            "fed_count": fed_count,
            "rejected_count": prepared.manifest.rejected_count,
            "source_file_count": diagnostics.source_file_count,
            "source_bytes": diagnostics.source_bytes,
            "hash_duration_s": diagnostics.hash_duration_s,
            "ingest_duration_s": diagnostics.ingest_duration_s,
            "hash_concurrency": diagnostics.hash_concurrency,
            "load_concurrency": diagnostics.load_concurrency,
            "batch_rows_high_water": diagnostics.batch_rows_high_water,
            "batch_bytes_high_water": diagnostics.batch_bytes_high_water,
            "feed_diagnostics": {
                "prefetch_units_high_water": feed_diagnostics.prefetch_units_high_water,
                "prefetch_mb_high_water": feed_diagnostics.prefetch_mb_high_water,
                "feeder_wait_s": feed_diagnostics.feeder_wait_s,
                "producer_rows_per_s": feed_diagnostics.producer_rows_per_s,
                "producer_bytes_per_s": feed_diagnostics.producer_bytes_per_s,
                "queue_units": feed_diagnostics.queue_units,
                "queue_bytes": feed_diagnostics.queue_bytes,
            },
        }
        print(stable_json(result), flush=True)


if __name__ == "__main__":
    main()
