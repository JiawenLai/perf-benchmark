from __future__ import annotations

from pathlib import Path
from dataclasses import replace

import pytest
from pydantic import ValidationError

from perf_benchmark.datasets.preparation import CanonicalInputKind
from perf_benchmark.datasets.preparation.configuration import (
    DatasetPreparationConfig,
    derive_preparation_intent,
)
from perf_benchmark.datasets.preparation.loaders import (
    LoaderCatalog,
    LoaderSettings,
    PhysicalRecord,
    built_in_loader_definitions,
)
from perf_benchmark.datasets.preparation.profiles import DatasetProbe
from perf_benchmark.datasets.preparation.routes import (
    PreparationRouteKind,
    ResolvedSourceRoute,
    ResolvedTokenizerRandomRoute,
    resolve_preparation_route,
)


def _probe() -> DatasetProbe:
    return DatasetProbe(
        (
            PhysicalRecord(
                "probe:1",
                0,
                {
                    "id": "one",
                    "messages": [{"role": "user", "content": "hello"}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 2},
                    "token_name": "user",
                    "created": "2026-08-07T10:00:00+00:00",
                },
            ),
        )
    )


def test_source_configuration_resolves_auto_requests_to_concrete_bindings(tmp_path):
    config = DatasetPreparationConfig(
        path=tmp_path / "source.jsonl",
        work_dir=tmp_path / "work",
        unit_kind="independent",
    )

    route = resolve_preparation_route(derive_preparation_intent(config), probe=_probe())

    assert isinstance(route, ResolvedSourceRoute)
    assert route.kind is PreparationRouteKind.SOURCE
    assert route.loader.definition.name == "local-json"
    assert route.profile.definition.name == "openai-messages"
    assert route.profile.settings == {}
    assert not hasattr(route, "plugin_instance")


def test_source_configuration_auto_selects_the_only_applicable_loader(tmp_path):
    builtin = built_in_loader_definitions()[0]
    external = replace(
        builtin,
        name="external-lines",
        applicable=lambda locator: locator.endswith(".rows"),
    )
    config = DatasetPreparationConfig(
        path=tmp_path / "source.rows",
        profile="openai-messages",
        work_dir=tmp_path / "work",
        unit_kind="independent",
    )

    route = resolve_preparation_route(
        derive_preparation_intent(config),
        loader_catalog=LoaderCatalog((builtin, external)),
    )

    assert route.loader.definition.name == "external-lines"


def test_source_configuration_rejects_ambiguous_automatic_loaders(tmp_path):
    builtin = built_in_loader_definitions()[0]
    competing = replace(builtin, name="competing-json")
    config = DatasetPreparationConfig(
        path=tmp_path / "source.jsonl",
        profile="openai-messages",
        work_dir=tmp_path / "work",
        unit_kind="independent",
    )

    with pytest.raises(ValueError, match="Loader.*ambiguous.*competing-json.*local-json"):
        resolve_preparation_route(
            derive_preparation_intent(config),
            loader_catalog=LoaderCatalog((builtin, competing)),
        )


def test_loader_settings_are_strictly_validated_before_route_freeze(tmp_path):
    config = DatasetPreparationConfig(
        path=tmp_path / "source.jsonl",
        loader="local-json",
        loader_settings={"batch_rows": "8"},
        profile="openai-messages",
        work_dir=tmp_path / "work",
        unit_kind="independent",
    )

    with pytest.raises(ValueError, match="batch_rows"):
        resolve_preparation_route(derive_preparation_intent(config))

    assert LoaderSettings(batch_rows=8).batch_rows == 8


def test_profile_settings_are_strictly_validated_before_route_freeze(tmp_path):
    config = DatasetPreparationConfig(
        path=tmp_path / "source.jsonl",
        profile="openai-messages",
        profile_settings={"legacy_aliases": True},
        work_dir=tmp_path / "work",
        unit_kind="independent",
    )

    with pytest.raises(ValueError, match="legacy_aliases"):
        resolve_preparation_route(derive_preparation_intent(config))


def test_tokenizer_random_route_has_no_loader_or_profile_slots(tmp_path):
    config = DatasetPreparationConfig(
        work_dir=tmp_path / "work",
        tokenizer=tmp_path / "tokenizer",
        unit_kind="independent",
        generation={
            "kind": "tokenizer-random",
            "input_kind": "completion",
            "count": 4,
            "input_tokens": {"kind": "constant", "value": 8},
            "requested_output_tokens": {"kind": "constant", "value": 3},
        },
    )

    route = resolve_preparation_route(derive_preparation_intent(config))

    assert isinstance(route, ResolvedTokenizerRandomRoute)
    assert route.kind is PreparationRouteKind.TOKENIZER_RANDOM
    assert route.input_kind is CanonicalInputKind.COMPLETION
    assert not hasattr(route, "loader")
    assert not hasattr(route, "profile")


@pytest.mark.parametrize(
    "values,message",
    [
        ({"path": ""}, "must not be empty"),
        ({}, "path.*generation"),
        (
            {
                "path": "source.jsonl",
                "tokenizer": "tokenizer",
                "generation": {
                    "kind": "tokenizer-random",
                    "input_kind": "chat",
                    "count": 1,
                    "input_tokens": {"kind": "constant", "value": 1},
                    "requested_output_tokens": {"kind": "constant", "value": 1},
                },
            },
            "forbids dataset.path",
        ),
    ],
)
def test_route_configuration_rejects_missing_or_inapplicable_source(tmp_path, values, message):
    with pytest.raises(ValidationError, match=message):
        DatasetPreparationConfig(work_dir=tmp_path / "work", unit_kind="independent", **values)


@pytest.mark.parametrize(
    "retired,replacement",
    [
        ("explicit-synthetic", "tokenizer-random"),
        ("token-corpus", "text-token-random"),
        ("empirical", "empirical-random"),
    ],
)
def test_retired_generation_names_have_actionable_migration_errors(
    tmp_path: Path, retired: str, replacement: str
):
    with pytest.raises(ValidationError, match=f"{retired}.*{replacement}"):
        DatasetPreparationConfig.model_validate(
            {
                "work_dir": tmp_path / "work",
                "unit_kind": "independent",
                "generation": {"kind": retired},
            }
        )


@pytest.mark.parametrize("retired", ["normalizer", "adapter", "builder"])
def test_retired_dataset_slot_names_have_migration_guidance(tmp_path: Path, retired: str):
    with pytest.raises(ValidationError, match=f"dataset.{retired}.*dataset.profile"):
        DatasetPreparationConfig.model_validate(
            {
                "path": "source.jsonl",
                "work_dir": tmp_path / "work",
                "unit_kind": "independent",
                retired: {"kind": "openai-messages"},
            }
        )
