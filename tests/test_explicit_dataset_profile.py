from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from perf_benchmark.config import DatasetConfig
from perf_benchmark.datasets.preparation.configuration import DatasetPreparationConfig


def _generation(kind: str) -> dict[str, object]:
    values: dict[str, object] = {
        "kind": kind,
        "input_kind": "chat",
        "count": 1,
    }
    if kind in {"tokenizer-random", "text-token-random"}:
        values.update(
            input_tokens={"kind": "constant", "value": 1},
            requested_output_tokens={"kind": "constant", "value": 1},
        )
    return values


def _tokenizer(config_type, tmp_path: Path):
    if config_type is DatasetConfig:
        return {"path": tmp_path / "tokenizer", "fingerprint": "test"}
    return tmp_path / "tokenizer"


@pytest.mark.parametrize("config_type", [DatasetConfig, DatasetPreparationConfig])
def test_source_route_requires_explicit_profile(config_type, tmp_path: Path) -> None:
    values = {
        "path": tmp_path / "dataset.jsonl",
        "unit_kind": "independent",
        "work_dir": tmp_path / "work",
    }
    if config_type is DatasetConfig:
        values.pop("unit_kind")

    with pytest.raises(ValidationError, match="dataset.profile is required"):
        config_type(**values)


@pytest.mark.parametrize("forbidden", ["source", "profile", "format"])
@pytest.mark.parametrize("config_type", [DatasetConfig, DatasetPreparationConfig])
def test_tokenizer_random_forbids_source_and_profile(
    config_type, forbidden: str, tmp_path: Path
) -> None:
    values = {
        "generation": _generation("tokenizer-random"),
        "tokenizer": _tokenizer(config_type, tmp_path),
        "unit_kind": "independent",
        "work_dir": tmp_path / "work",
    }
    if forbidden == "source":
        values["path"] = tmp_path / "dataset.jsonl"
    elif forbidden == "format":
        values["format"] = "jsonl"
    else:
        values["profile"] = "openai-messages"
    if config_type is DatasetConfig:
        values.pop("unit_kind")

    with pytest.raises(ValidationError, match="tokenizer-random forbids"):
        config_type(**values)


@pytest.mark.parametrize("kind", ["text-token-random", "empirical-random"])
@pytest.mark.parametrize("config_type", [DatasetConfig, DatasetPreparationConfig])
@pytest.mark.parametrize("missing", ["source", "profile"])
def test_source_backed_generation_requires_source_and_profile(
    config_type, kind: str, missing: str, tmp_path: Path
) -> None:
    values = {
        "path": tmp_path / "dataset.jsonl",
        "profile": "openai-messages",
        "generation": _generation(kind),
        "tokenizer": _tokenizer(config_type, tmp_path),
        "unit_kind": "independent",
        "work_dir": tmp_path / "work",
    }
    values.pop("path" if missing == "source" else "profile")
    if config_type is DatasetConfig:
        values.pop("unit_kind")

    with pytest.raises(ValidationError, match="requires dataset.path|dataset.profile is required"):
        config_type(**values)


@pytest.mark.parametrize("config_type", [DatasetConfig, DatasetPreparationConfig])
def test_auto_profile_request_is_rejected(config_type, tmp_path: Path) -> None:
    values = {
        "path": tmp_path / "dataset.jsonl",
        "profile": "auto",
        "unit_kind": "independent",
        "work_dir": tmp_path / "work",
    }
    if config_type is DatasetConfig:
        values.pop("unit_kind")

    with pytest.raises(ValidationError, match="automatic Profile resolution is retired"):
        config_type(**values)


@pytest.mark.parametrize("kind", ["text-token-random", "empirical-random"])
@pytest.mark.parametrize("config_type", [DatasetConfig, DatasetPreparationConfig])
def test_source_backed_generation_with_profile_is_accepted(
    config_type, kind: str, tmp_path: Path
) -> None:
    values = {
        "path": tmp_path / "dataset.jsonl",
        "profile": "openai-messages",
        "generation": _generation(kind),
        "tokenizer": _tokenizer(config_type, tmp_path),
        "unit_kind": "independent",
        "work_dir": tmp_path / "work",
    }
    if config_type is DatasetConfig:
        values.pop("unit_kind")

    config_type(**values)


@pytest.mark.parametrize("config_type", [DatasetConfig, DatasetPreparationConfig])
def test_source_and_tokenizer_random_routes_are_accepted(
    config_type, tmp_path: Path
) -> None:
    common = {"unit_kind": "independent", "work_dir": tmp_path / "work"}
    source = {
        **common,
        "path": tmp_path / "dataset.jsonl",
        "profile": "openai-messages",
    }
    generated = {
        **common,
        "generation": _generation("tokenizer-random"),
        "tokenizer": _tokenizer(config_type, tmp_path),
    }
    if config_type is DatasetConfig:
        source.pop("unit_kind")
        generated.pop("unit_kind")

    config_type(**source)
    config_type(**generated)
