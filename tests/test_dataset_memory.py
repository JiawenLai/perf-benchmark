from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


def _write_large_jsonl(path: Path, rows: int, content_size: int) -> None:
    payload = "x" * content_size
    with path.open("w", encoding="utf-8") as stream:
        for index in range(rows):
            stream.write(
                json.dumps(
                    {
                        "id": f"request-{index}",
                        "token_name": "one-long-lived-user",
                        "created": index,
                        "messages": [{"role": "user", "content": payload}],
                    },
                    separators=(",", ":"),
                )
                + "\n"
            )


def _run_pipeline_in_child(source: Path, work_dir: Path, conversations: bool) -> dict:
    builder = (
        "ConversationTraceBuilder(allow_user_key_fallback=True, idle_gap_seconds=1000000)"
        if conversations
        else "IndependentRequestBuilder()"
    )
    script = f"""
import json, resource, sys
from pathlib import Path
from perf_benchmark.datasets.pipeline.builders import ConversationTraceBuilder, IndependentRequestBuilder
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.io.readers import JsonlReader

prepared = DatasetPipeline(JsonlReader(), OpenAIMessagesNormalizer(), {builder}).prepare(
    Path({str(source)!r}),
    DatasetPrepareConfig(
        work_dir=Path({str(work_dir)!r}),
        memory_budget_mb=64,
        ingest_batch_rows=64,
        ingest_batch_bytes=256 * 1024,
    ),
)
rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
rss_mb = rss / (1024 * 1024) if sys.platform == 'darwin' else rss / 1024
print(json.dumps({{'rss_mb': rss_mb, 'units': prepared.manifest.unit_count}}))
"""
    completed = subprocess.run(
        [sys.executable, "-c", script],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(completed.stdout)


def test_independent_preparation_has_bounded_rss(tmp_path: Path) -> None:
    source = tmp_path / "large.jsonl"
    _write_large_jsonl(source, rows=20_000, content_size=2048)

    result = _run_pipeline_in_child(source, tmp_path / "work", conversations=False)

    assert result["units"] == 20_000
    assert result["rss_mb"] < 120


def test_single_large_user_group_is_not_materialized(tmp_path: Path) -> None:
    source = tmp_path / "one-user.jsonl"
    nightly = os.getenv("PERF_RUN_LARGE_DATA_TESTS") == "1"
    rows = 2_000_000 if nightly else 15_000
    _write_large_jsonl(source, rows=rows, content_size=16 if nightly else 1024)

    result = _run_pipeline_in_child(source, tmp_path / "work", conversations=True)

    assert result["units"] == 1
    assert result["rss_mb"] < 120


def _run_generated_staircase_child(count: int, work_dir: Path) -> dict:
    source = work_dir.parent / f"count-{count}.json"
    source.write_text(json.dumps({"count": count}), encoding="utf-8")
    script = f"""
import json, resource, sys
from pathlib import Path
from perf_benchmark.core.models import ChatInput, Message, NormalizedRequest
from perf_benchmark.datasets.pipeline.builders import IndependentRequestBuilder
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.io.readers import RawRecord

class GeneratedReader:
    name = "generated-memory-staircase"
    version = "1"
    def read(self, source):
        count = json.loads(Path(source).read_text())["count"]
        for index in range(count):
            yield RawRecord(index, f"generated:{{index}}")

class CompactNormalizer:
    name = "compact-memory-staircase"
    version = "1"
    def normalize(self, raw):
        return NormalizedRequest(
            source_request_id=f"request-{{raw.value}}",
            input=ChatInput((Message("user", "x"),)),
            user_key=None,
            conversation_key=None,
            created_at=None,
            completed_at=None,
            stable_sequence=raw.value,
            expected_input_tokens=1,
            expected_output_tokens=1,
        )

prepared = DatasetPipeline(
    GeneratedReader(), CompactNormalizer(), IndependentRequestBuilder()
).prepare(
    Path({str(source)!r}),
    DatasetPrepareConfig(
        work_dir=Path({str(work_dir)!r}),
        memory_budget_mb=32,
        ingest_batch_rows=2000,
        ingest_batch_bytes=256 * 1024,
    ),
)
rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
rss_mb = rss / (1024 * 1024) if sys.platform == "darwin" else rss / 1024
print(json.dumps({{"rss_mb": rss_mb, "units": prepared.manifest.unit_count}}))
"""
    completed = subprocess.run(
        [sys.executable, "-c", script],
        check=True,
        capture_output=True,
        text=True,
        timeout=900,
    )
    return json.loads(completed.stdout)


@pytest.mark.skipif(
    os.getenv("PERF_RUN_LARGE_DATA_TESTS") != "1",
    reason="set PERF_RUN_LARGE_DATA_TESTS=1 to run the 100k/1m/2m memory gate",
)
def test_preparation_rss_is_flat_across_large_data_staircase(tmp_path: Path) -> None:
    counts = (100_000, 1_000_000, 2_000_000)
    results = [
        _run_generated_staircase_child(count, tmp_path / f"work-{count}") for count in counts
    ]

    assert [result["units"] for result in results] == list(counts)
    rss_values = [result["rss_mb"] for result in results]
    print(json.dumps(dict(zip(counts, rss_values)), sort_keys=True))
    assert max(rss_values) < 128
    assert max(rss_values) - min(rss_values) < 32
