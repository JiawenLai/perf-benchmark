from __future__ import annotations

import json
from pathlib import Path

import pytest

from perf_benchmark.datasets.io.readers import DatasetReadError, HuggingFaceReader


def test_legacy_hub_descriptor_is_rejected(tmp_path: Path) -> None:
    source = tmp_path / "legacy.json"
    source.write_text(
        json.dumps(
            {
                "dataset": "openai/gsm8k",
                "subset": "main",
                "split": "test",
                "revision": "0123456789abcdef",
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(DatasetReadError, match="legacy inline Hub Dataset descriptors"):
        HuggingFaceReader().prepare_source(source)
