import json
from pathlib import Path

import pytest

from perf_benchmark.datasets.io.readers import DatasetReadError, HuggingFaceReader
from perf_benchmark.generation import integer_distribution


ROOT = Path(__file__).parents[1]
EXAMPLES = ROOT / "docs/examples"


def test_examples_have_one_canonical_location() -> None:
    assert EXAMPLES.is_dir()
    assert not (ROOT / "examples").exists()


def test_example_assets_are_valid() -> None:
    for path in EXAMPLES.glob("assets/*.json"):
        manifest = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(manifest, dict)
        if path.name.startswith("huggingface"):
            with pytest.raises(DatasetReadError, match="must be prepared"):
                list(HuggingFaceReader().read(path))
        elif "synthetic" in path.name:
            integer_distribution(manifest["input_tokens"], "input_tokens")
            integer_distribution(manifest["output_tokens"], "output_tokens")
            conversations = manifest.get("conversations")
            if conversations:
                integer_distribution(conversations["turns"], "turns")
                integer_distribution(
                    conversations["next_turn_added_tokens"], "next_turn_added_tokens"
                )
