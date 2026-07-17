from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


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
from perf_benchmark.datasets.builders import ConversationTraceBuilder, IndependentRequestBuilder
from perf_benchmark.datasets.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.readers import JsonlReader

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
    _write_large_jsonl(source, rows=15_000, content_size=1024)

    result = _run_pipeline_in_child(source, tmp_path / "work", conversations=True)

    assert result["units"] == 1
    assert result["rss_mb"] < 120

