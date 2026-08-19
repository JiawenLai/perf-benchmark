from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from perf_benchmark.config import DatasetConfig


ROOT = Path(__file__).parents[1]
PUBLIC_DOCUMENTS = (ROOT / "README.md", *(ROOT / "docs").glob("*.md"))
RETIRED_PREPARATION_SYMBOLS = (
    "CanonicalRecordStore",
    "PreparationJournal",
    "SelectionArtifact",
    "selection_store_identity",
    "database_bytes",
    "session_sample_rate",
    "UserIdleGap",
)


def test_production_code_has_no_retired_preparation_or_session_paths() -> None:
    source = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (ROOT / "perf_benchmark").rglob("*.py")
    )

    assert all(symbol not in source for symbol in RETIRED_PREPARATION_SYMBOLS)


def test_public_documents_do_not_publish_retired_configuration_paths() -> None:
    public_text = "\n".join(path.read_text(encoding="utf-8") for path in PUBLIC_DOCUMENTS)

    assert all(
        path not in public_text
        for path in ("target.base_url", "dataset.work_dir", "results.database")
    )


def test_dataset_config_rejects_retired_session_membership_inference(
    tmp_path: Path,
) -> None:
    values = {
        "path": tmp_path / "source.jsonl",
        "profile": "openai-messages",
        "work_dir": tmp_path / "work",
    }

    with pytest.raises(ValidationError, match="conversation_partition"):
        DatasetConfig(
            **values,
            conversation_partition={"kind": "user-idle-gap", "idle_gap_seconds": 10},
        )
