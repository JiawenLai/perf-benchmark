from __future__ import annotations

from support import configured_effective_config

from dataclasses import replace
import json

import pytest
from pydantic import BaseModel, ConfigDict, StrictInt, StrictStr

from perf_benchmark.core.errors import ProfilePreparationError
from perf_benchmark.application.preparation.workload_preparer import PreparationIntent, WorkloadPreparer
from perf_benchmark.config import (
    ClosedLoopTrialsConfig,
    DatasetConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.datasets.preparation import CanonicalInputKind
from perf_benchmark.datasets.preparation.cache import PreparedDatasetCache
from perf_benchmark.datasets.preparation.profiles import (
    ProfileCapabilities,
    ProfileCatalog,
    ProfileDefinition,
    built_in_profile_definitions,
)
from perf_benchmark.datasets.preparation.routes import (
    ResolvedEmpiricalRandomRoute,
    ResolvedSlotBinding,
    ResolvedSourceRoute,
    ResolvedTextTokenRandomRoute,
    resolve_source_route,
)


class _NestedSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    labels: list[StrictStr]
    options: dict[StrictStr, list[StrictStr]]


class _MutableValue:
    pass


class _MutableSettings(BaseModel):
    model_config = ConfigDict(
        arbitrary_types_allowed=True,
        extra="forbid",
        strict=True,
    )

    value: _MutableValue


class _TypedKeySettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    values: dict[StrictInt, list[StrictStr]]


class _MixedKeySettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    values: dict[StrictInt | StrictStr, list[StrictStr]]


def _profile_definition(
    *,
    version: str = "1",
    capabilities: ProfileCapabilities | None = None,
) -> ProfileDefinition:
    return ProfileDefinition(
        name="external-profile",
        version=version,
        capabilities=capabilities
        or ProfileCapabilities(
            input_kinds=(CanonicalInputKind.CHAT,),
            unit_kinds=("independent",),
        ),
        factory=lambda settings: settings,
        settings_model=_NestedSettings,
        origin="test",
    )


def test_resolved_profile_binding_deeply_freezes_settings_and_capabilities():
    input_kinds = [CanonicalInputKind.CHAT]
    unit_kinds = ["independent"]
    labels = ["one"]
    options = {"headers": ["first"]}
    definition = _profile_definition(
        capabilities=ProfileCapabilities(
            input_kinds=input_kinds,
            unit_kinds=unit_kinds,
        )
    )

    route = resolve_source_route(
        profile="external-profile",
        profile_settings={"labels": labels, "options": options},
        profile_catalog=ProfileCatalog((definition,)),
    )

    input_kinds.append(CanonicalInputKind.COMPLETION)
    unit_kinds.append("session")
    labels.append("two")
    options["headers"].append("second")

    assert route.profile.definition.capabilities.input_kinds == (CanonicalInputKind.CHAT,)
    assert route.profile.definition.capabilities.unit_kinds == ("independent",)
    assert route.profile.settings == {
        "labels": ("one",),
        "options": {"headers": ("first",)},
    }
    with pytest.raises(TypeError):
        route.profile.settings["options"]["headers"] += ("third",)


def test_profile_binding_strictly_validates_settings_during_resolution():
    with pytest.raises(ProfilePreparationError) as caught:
        resolve_source_route(
            profile="external-profile",
            profile_settings={
                "labels": [],
                "options": {},
                "unknown": True,
            },
            profile_catalog=ProfileCatalog((_profile_definition(),)),
        )
    assert caught.value.code == "profile_settings_invalid"
    assert caught.value.context["summary"] == "ValidationError (details redacted)"


def test_profile_binding_rejects_settings_that_cannot_be_deeply_frozen():
    definition = ProfileDefinition(
        name="mutable-profile",
        version="1",
        capabilities=ProfileCapabilities(
            input_kinds=(CanonicalInputKind.CHAT,),
            unit_kinds=("independent",),
        ),
        factory=lambda settings: settings,
        settings_model=_MutableSettings,
        origin="test",
    )

    with pytest.raises(ProfilePreparationError) as caught:
        resolve_source_route(
            profile="mutable-profile",
            profile_settings={"value": _MutableValue()},
            profile_catalog=ProfileCatalog((definition,)),
        )
    assert caught.value.code == "profile_settings_invalid"
    assert caught.value.context["summary"] == "TypeError (details redacted)"


def test_profile_binding_preserves_validated_nested_mapping_key_types():
    definition = ProfileDefinition(
        name="typed-key-profile",
        version="1",
        capabilities=ProfileCapabilities(
            input_kinds=(CanonicalInputKind.CHAT,),
            unit_kinds=("independent",),
        ),
        factory=lambda settings: settings,
        settings_model=_TypedKeySettings,
        origin="test",
    )

    route = resolve_source_route(
        profile="typed-key-profile",
        profile_settings={"values": {1: ["one"]}},
        profile_catalog=ProfileCatalog((definition,)),
    )

    assert route.profile.settings["values"] == {1: ("one",)}
    assert 1 in route.profile.settings["values"]


@pytest.mark.parametrize(
    "route_type, values",
    [
        (ResolvedSourceRoute, {}),
        (
            ResolvedTextTokenRandomRoute,
            {
                "source_locator": "source.jsonl",
                "generation": object(),
                "input_kind": CanonicalInputKind.CHAT,
                "unit_kind": "independent",
                "tokenizer": object(),
            },
        ),
        (
            ResolvedEmpiricalRandomRoute,
            {
                "source_locator": "source.jsonl",
                "generation": object(),
                "input_kind": CanonicalInputKind.CHAT,
                "unit_kind": "independent",
                "tokenizer": object(),
            },
        ),
    ],
)
def test_every_source_backed_route_requires_a_profile_slot_binding(route_type, values):
    binding = resolve_source_route(
        profile="external-profile",
        profile_settings={"labels": [], "options": {}},
        profile_catalog=ProfileCatalog((_profile_definition(),)),
    ).profile
    invalid = ResolvedSlotBinding(
        slot="other",
        contract_version=binding.contract_version,
        definition=binding.definition,
        settings={"labels": [], "options": {}},
    )

    other_contract = ResolvedSlotBinding(
        slot=binding.slot,
        contract_version="dataset-profile-v2",
        definition=binding.definition,
        settings={"labels": [], "options": {}},
    )

    with pytest.raises(ValueError, match="Profile Slot"):
        route_type(profile=invalid, **values)
    with pytest.raises(ValueError, match="Profile Slot"):
        route_type(profile=other_contract, **values)


def test_prepared_cache_identity_uses_the_frozen_profile_binding(tmp_path):
    first = resolve_source_route(
        profile="external-profile",
        profile_settings={"labels": ["one"], "options": {}},
        profile_catalog=ProfileCatalog((_profile_definition(version="1"),)),
    ).profile
    second = resolve_source_route(
        profile="external-profile",
        profile_settings={"labels": ["one"], "options": {}},
        profile_catalog=ProfileCatalog((_profile_definition(version="2"),)),
    ).profile
    other_settings = resolve_source_route(
        profile="external-profile",
        profile_settings={"labels": ["two"], "options": {}},
        profile_catalog=ProfileCatalog((_profile_definition(version="1"),)),
    ).profile
    other_contract = ResolvedSlotBinding(
        slot=first.slot,
        contract_version="dataset-profile-v2",
        definition=first.definition,
        settings={"labels": ["one"], "options": {}},
    )
    cache = PreparedDatasetCache(tmp_path / "cache")

    key = cache.key({}, "source.jsonl", 7, first)

    assert cache.key({}, "source.jsonl", 7, second) != key
    assert cache.key({}, "source.jsonl", 7, other_settings) != key
    assert cache.key({}, "source.jsonl", 7, other_contract) != key


def test_prepared_cache_identity_preserves_typed_profile_setting_keys(tmp_path):
    definition = ProfileDefinition(
        name="mixed-key-profile",
        version="1",
        capabilities=ProfileCapabilities(
            input_kinds=(CanonicalInputKind.CHAT,),
            unit_kinds=("independent",),
        ),
        factory=lambda settings: settings,
        settings_model=_MixedKeySettings,
        origin="test",
    )
    catalog = ProfileCatalog((definition,))
    integer_key = resolve_source_route(
        profile="mixed-key-profile",
        profile_settings={"values": {1: ["one"]}},
        profile_catalog=catalog,
    ).profile
    string_key = resolve_source_route(
        profile="mixed-key-profile",
        profile_settings={"values": {"1": ["one"]}},
        profile_catalog=catalog,
    ).profile
    cache = PreparedDatasetCache(tmp_path / "cache")

    assert cache.key({}, "source.jsonl", 7, integer_key) != cache.key(
        {}, "source.jsonl", 7, string_key
    )


@pytest.mark.asyncio
async def test_workload_preparation_discovers_and_resolves_one_profile_binding(
    tmp_path, monkeypatch
):
    source = tmp_path / "source.jsonl"
    source.write_text(
        json.dumps(
            {
                "id": "request-1",
                "messages": [{"role": "user", "content": "hello"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                "token_name": "user-1",
                "created": "2026-08-09T00:00:00Z",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    base = next(
        definition
        for definition in built_in_profile_definitions()
        if definition.name == "openai-messages"
    )
    versions = (replace(base, name="external-profile", version="1"),)
    discoveries: list[str] = []

    def discover(_cls):
        version = str(len(discoveries) + 1)
        discoveries.append(version)
        return ProfileCatalog((replace(versions[0], version=version),))

    monkeypatch.setattr(ProfileCatalog, "discover", classmethod(discover))
    config = configured_effective_config(
        target=TargetConfig(base_url="http://localhost", model="model"),
        dataset=DatasetConfig(
            path=source,
            profile="external-profile",
            work_dir=tmp_path / "work",
        ),
        trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
        results=ResultsConfig(database=tmp_path / "results.db"),
    )

    async def preflight_model(*_args):
        return "model"

    async def probe_server_diagnostics(_graph, _api_key):
        return {}

    plan = await WorkloadPreparer(
        preflight_model=preflight_model,
        probe_server_diagnostics=probe_server_diagnostics,
    ).prepare(PreparationIntent(config))

    assert discoveries == ["1"]
    assert plan.route.profile.definition.version == "1"
    plan.scope.release()
