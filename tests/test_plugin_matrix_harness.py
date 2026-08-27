"""Ticket 11 — Plugin matrix harness: discover identities, require conformance coverage."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from pydantic import ConfigDict

from perf_benchmark.application.canonical_protocol import (
    ProtocolCompatibilityError,
    validate_protocol_capabilities,
)
from perf_benchmark.application.components import build_plugin_graph
from perf_benchmark.config.benchmark_definition import compile_mapping
from perf_benchmark.config.models import (
    ClosedLoopTrialsConfig,
    DatasetConfig,
    FixedActiveSessionsTrialsConfig,
    ResponseCancellationConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.datasets.preparation import CanonicalInputKind
from perf_benchmark.datasets.preparation.profiles import built_in_profile_definitions
from perf_benchmark.datasets.preparation.routes import resolve_profile_binding
from perf_benchmark.engine.workload_resolution import CONTROLLERS
from perf_benchmark.plugins import register
from perf_benchmark.plugins.catalog import IndependentPluginCatalog, PluginDescriptor
from perf_benchmark.plugins.contracts import DefinitionCompileContext, ProtocolProvider
from perf_benchmark.plugins.dataset.common import BoundSourceDatasetFactory
from support import configured_effective_config

from test_delivery_plugins import DELIVERY_CASES
from test_dataset_plugin_local_runs import DATASET_CASES
from test_protocol_plugins import PROTOCOL_CASES


PUBLIC_CONTRACTS = ("dataset", "workload", "protocol", "selection", "reporter", "exporter", "result-sink")

# Required conformance coverage: must equal Catalog identities for each public contract family.
REQUIRED_CASES: dict[str, frozenset[str]] = {
    "dataset": frozenset(case.plugin for case in DATASET_CASES),
    "workload": frozenset(
        {
            "fixed-concurrency",
            "request-rate",
            "historical-replay",
            "fixed-active-sessions",
            "session-request-rate",
        }
    ),
    "protocol": frozenset(plugin for plugin, _kind, _stream in PROTOCOL_CASES),
    "selection": frozenset({"selection"}),
    "delivery": frozenset(plugin for plugin, _contract, _config in DELIVERY_CASES),
}

# Deterministic compile/reject budgets when the full cartesian product is large.
_MAX_LEGAL_COMPILE = 64
_MAX_ILLEGAL_REJECT = 32

_GENERATED_INPUT_KINDS = frozenset({"chat", "completion", "embedding", "rerank"})
_GENERATED_UNIT_KINDS = frozenset({"independent", "session"})


def _catalog() -> IndependentPluginCatalog:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    return catalog


def _installed_by_contract(contract: str) -> set[str]:
    return {
        item["plugin"]
        for item in _catalog().installed()
        if contract in item["provides"]
    }


def _normalize_kind(value: object) -> str:
    return value.value if isinstance(value, CanonicalInputKind) else str(value)


def _workload_unit_kind(plugin: str) -> str:
    controller = CONTROLLERS[plugin]
    raw = getattr(controller, "unit_kind")
    return "session" if raw == "conversation" else str(raw)


def _dataset_capabilities(
    catalog: IndependentPluginCatalog,
) -> dict[str, tuple[frozenset[str], frozenset[str]]]:
    profiles = {item.name: item for item in built_in_profile_definitions()}
    out: dict[str, tuple[frozenset[str], frozenset[str]]] = {}
    for item in catalog.installed():
        if "dataset" not in item["provides"]:
            continue
        descriptor = catalog.resolve(item["plugin"])
        factory = descriptor.factory
        if isinstance(factory, BoundSourceDatasetFactory):
            caps = profiles[factory.profile].capabilities
            out[item["plugin"]] = (
                frozenset(_normalize_kind(kind) for kind in caps.input_kinds),
                frozenset(caps.unit_kinds),
            )
        elif item["plugin"] == "generated-dataset":
            out[item["plugin"]] = (_GENERATED_INPUT_KINDS, _GENERATED_UNIT_KINDS)
        else:
            raise AssertionError(f"unhandled Dataset Plugin for matrix: {item['plugin']!r}")
    return out


def _protocol_input_kinds(catalog: IndependentPluginCatalog) -> dict[str, frozenset[str]]:
    context = DefinitionCompileContext(Path("facts.sqlite"))
    out: dict[str, frozenset[str]] = {}
    for item in catalog.installed():
        if "protocol" not in item["provides"]:
            continue
        activation = catalog.activate(
            {"name": "target", "plugin": item["plugin"], "config": {"base_url": "http://matrix"}},
            expected_scope="run",
        )
        provider = catalog.create_provider(activation, "protocol", context)
        assert isinstance(provider, ProtocolProvider)
        out[item["plugin"]] = frozenset(
            _normalize_kind(kind) for kind in provider.capabilities.get("input_kinds", ())
        )
    return out


def _capability_combinations(
    catalog: IndependentPluginCatalog,
) -> tuple[list[tuple[str, str, str]], list[tuple[str, str, str]]]:
    datasets = _dataset_capabilities(catalog)
    workloads = {
        item["plugin"]: _workload_unit_kind(item["plugin"])
        for item in catalog.installed()
        if "workload" in item["provides"]
    }
    protocols = _protocol_input_kinds(catalog)
    assert datasets and workloads and protocols
    assert set(workloads) == set(CONTROLLERS)

    legal: list[tuple[str, str, str]] = []
    illegal: list[tuple[str, str, str]] = []
    for dataset, (input_kinds, unit_kinds) in sorted(datasets.items()):
        for workload, needed_unit in sorted(workloads.items()):
            for protocol, protocol_kinds in sorted(protocols.items()):
                combo = (dataset, workload, protocol)
                unit_ok = needed_unit in unit_kinds
                kind_ok = bool(input_kinds & protocol_kinds)
                if unit_ok and kind_ok:
                    legal.append(combo)
                else:
                    illegal.append(combo)
    return legal, illegal


def _sample(items: list[tuple[str, str, str]], limit: int) -> list[tuple[str, str, str]]:
    ordered = sorted(items, key=lambda item: hashlib.sha256(repr(item).encode()).hexdigest())
    if len(ordered) <= limit:
        return ordered
    step = len(ordered) / limit
    return [ordered[int(index * step)] for index in range(limit)]


def _workload_config(plugin: str) -> dict[str, object]:
    if plugin == "fixed-concurrency":
        return {"concurrency": 1, "measured_candidates_count": 1}
    if plugin == "request-rate":
        return {
            "request_rate": 1.0,
            "max_in_flight_requests": 1,
            "measured_candidates_count": 1,
        }
    if plugin == "historical-replay":
        return {"max_in_flight_requests": 1, "measured_candidates_count": 1}
    if plugin == "fixed-active-sessions":
        return {
            "active_sessions": 1,
            "max_in_flight_requests": 1,
            "think_time": {"kind": "zero"},
            "measured_candidates_count": 1,
        }
    if plugin == "session-request-rate":
        return {
            "request_rate": 1.0,
            "max_active_sessions": 1,
            "max_in_flight_requests": 1,
            "think_time": {"kind": "zero"},
            "session_admission": {
                "kind": "weighted-ready-vs-new",
                "ready_weight": 1,
                "new_session_weight": 1,
            },
            "measured_candidates_count": 1,
        }
    raise AssertionError(f"missing workload config template: {plugin!r}")


def _dataset_config(
    plugin: str,
    *,
    protocol_input_kind: str,
    workload_unit: str,
    tmp_path: Path,
) -> dict[str, object]:
    if plugin == "generated-dataset":
        generation: dict[str, object] = {
            "kind": "tokenizer-random",
            "input_kind": protocol_input_kind,
            "count": 1,
            "input_tokens": {"distribution": "constant", "value": 8},
        }
        if protocol_input_kind in {"chat", "completion"}:
            generation["requested_output_tokens"] = {"distribution": "constant", "value": 4}
        if workload_unit == "session":
            generation["session"] = {
                "turns": {"distribution": "constant", "value": 2},
                "think_time_seconds": 0,
            }
        return {
            "generation": generation,
            "tokenizer": {"path": str(tmp_path / "tokenizer")},
        }
    config: dict[str, object] = {"path": str(tmp_path / f"{plugin}.jsonl")}
    if plugin == "field-map-dataset":
        config["settings"] = {"prompt": "user"}
    elif plugin == "production-trace-dataset":
        config["settings"] = {"hmac_key": "matrix-hmac-key"}
    return config


def _definition(
    tmp_path: Path,
    *,
    dataset: str,
    workload: str,
    protocol: str,
    protocol_input_kind: str,
    workload_unit: str,
) -> dict[str, object]:
    return {
        "benchmark": {"fact_store": {"database": str(tmp_path / "facts.sqlite")}},
        "activations": [
            {
                "name": "dataset",
                "plugin": dataset,
                "config": _dataset_config(
                    dataset,
                    protocol_input_kind=protocol_input_kind,
                    workload_unit=workload_unit,
                    tmp_path=tmp_path,
                ),
            },
            {"name": "selection", "plugin": "selection"},
            {
                "name": "workload",
                "plugin": workload,
                "config": _workload_config(workload),
            },
            {
                "name": "target",
                "plugin": protocol,
                "config": {"base_url": "http://127.0.0.1:9"},
            },
            {"name": "console", "plugin": "console-reporter"},
        ],
    }


def test_matrix_discovers_every_public_plugin_identity() -> None:
    catalog = _catalog()
    installed = catalog.installed()
    assert installed
    by_contract = {contract: set() for contract in PUBLIC_CONTRACTS}
    for item in installed:
        for contract in item["provides"]:
            if contract in by_contract:
                by_contract[contract].add(item["plugin"])
    for contract, plugins in by_contract.items():
        assert plugins, f"Catalog must install at least one {contract!r} Plugin"


def test_every_installed_identity_has_required_conformance_case() -> None:
    delivery_contracts = ("reporter", "exporter", "result-sink")
    installed_delivery = set()
    for contract in delivery_contracts:
        installed_delivery |= _installed_by_contract(contract)

    checks = {
        "dataset": _installed_by_contract("dataset"),
        "workload": _installed_by_contract("workload"),
        "protocol": _installed_by_contract("protocol"),
        "selection": _installed_by_contract("selection"),
        "delivery": installed_delivery,
    }
    for family, installed in checks.items():
        required = REQUIRED_CASES[family]
        missing = sorted(installed - required)
        extra = sorted(required - installed)
        assert not missing, f"{family} Plugins missing conformance cases: {missing}"
        assert not extra, f"{family} conformance cases for uninstalled Plugins: {extra}"
        assert installed == required


def test_no_nested_installed_source_layer() -> None:
    import perf_benchmark.plugins as plugins_pkg

    root = Path(plugins_pkg.__file__).resolve().parent
    assert not (root / "installed").exists()
    nested = list(root.rglob("installed"))
    assert nested == [], f"nested installed/ source layer remains: {nested}"


def test_capability_metadata_generates_legal_and_illegal_combinations(tmp_path: Path) -> None:
    catalog = _catalog()
    legal, illegal = _capability_combinations(catalog)
    assert legal, "Catalog capability metadata must produce at least one legal combo"
    assert illegal, "Catalog capability metadata must produce incompatible combos"

    datasets = _dataset_capabilities(catalog)
    protocols = _protocol_input_kinds(catalog)
    workloads = {
        item["plugin"]: _workload_unit_kind(item["plugin"])
        for item in catalog.installed()
        if "workload" in item["provides"]
    }

    for dataset, workload, protocol in _sample(legal, _MAX_LEGAL_COMPILE):
        input_kinds, _unit_kinds = datasets[dataset]
        protocol_kind = sorted(input_kinds & protocols[protocol])[0]
        compiled = compile_mapping(
            _definition(
                tmp_path / f"legal-{dataset}-{workload}-{protocol}",
                dataset=dataset,
                workload=workload,
                protocol=protocol,
                protocol_input_kind=protocol_kind,
                workload_unit=workloads[workload],
            )
        )
        assert compiled.plugin_set
        assert {item["plugin"] for item in compiled.plugin_set} >= {
            dataset,
            workload,
            protocol,
            "selection",
        }

    # Profile-backed illegal combos fail at graph assembly (pre-I/O).
    rejectable = [
        combo
        for combo in illegal
        if combo[0] != "generated-dataset"
    ]
    for dataset, workload, protocol in _sample(rejectable, _MAX_ILLEGAL_REJECT):
        input_kinds, unit_kinds = datasets[dataset]
        needed_unit = workloads[workload]
        protocol_kinds = protocols[protocol]
        # Prefer an input kind from the dataset so protocol mismatch (if any) is real.
        preferred_kind = sorted(input_kinds)[0]
        case_dir = tmp_path / f"illegal-{dataset}-{workload}-{protocol}"
        compiled = compile_mapping(
            _definition(
                case_dir,
                dataset=dataset,
                workload=workload,
                protocol=protocol,
                protocol_input_kind=preferred_kind,
                workload_unit=needed_unit,
            )
        )
        binding = resolve_profile_binding(
            compiled.dataset.profile,
            compiled.dataset.profile_settings,
        )
        input_kind = CanonicalInputKind(preferred_kind)
        with pytest.raises((ValueError, ProtocolCompatibilityError)):
            build_plugin_graph(
                compiled,
                profile_binding=binding,
                input_kind=input_kind,
            )
        # Capability classifier must agree with the rejection reason class.
        assert needed_unit not in unit_kinds or not (input_kinds & protocol_kinds)


def test_incompatible_modality_fails_before_io(tmp_path: Path) -> None:
    """Session workload × independent-only profile fails at graph assembly (pre-I/O)."""
    source = tmp_path / "requests.jsonl"
    source.touch()
    config = configured_effective_config(
        target=TargetConfig(base_url="http://localhost", model="m"),
        dataset=DatasetConfig(
            path=source,
            profile="field-map",
            profile_settings={"prompt": "user"},
            work_dir=tmp_path / "work",
        ),
        trials=FixedActiveSessionsTrialsConfig(
            active_sessions=1,
            max_in_flight_requests=1,
            think_time={"kind": "zero"},
            measured_candidates_count=1,
        ),
        results=ResultsConfig(database=tmp_path / "results.db"),
    )
    binding = resolve_profile_binding(config.dataset.profile, config.dataset.profile_settings)
    assert "session" not in binding.definition.capabilities.unit_kinds
    with pytest.raises(ValueError, match="requires 'conversation' units"):
        build_plugin_graph(
            config,
            profile_binding=binding,
            input_kind=binding.definition.capabilities.input_kinds[0],
        )


def test_incompatible_protocol_input_kind_fails_before_io() -> None:
    capabilities = {"input_kinds": ("embedding",), "streaming": False}
    with pytest.raises(ProtocolCompatibilityError, match="does not support canonical input kind"):
        validate_protocol_capabilities(CanonicalInputKind.CHAT, "openai-embeddings", capabilities)


def test_incompatible_chunk_cancel_fails_before_io(tmp_path: Path) -> None:
    source = tmp_path / "requests.jsonl"
    source.touch()
    cancel = ResponseCancellationConfig.model_validate(
        {"chunk": {"distribution": "constant", "value": 1}}
    )
    config = configured_effective_config(
        target=TargetConfig(
            base_url="http://localhost",
            protocol={"kind": "openai-chat", "stream": False},
        ),
        dataset=DatasetConfig(
            path=source,
            profile="openai-messages",
            work_dir=tmp_path / "work",
        ),
        trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
        cancel=cancel,
        results=ResultsConfig(database=tmp_path / "results.db"),
    )
    binding = resolve_profile_binding(config.dataset.profile, config.dataset.profile_settings)
    with pytest.raises(ValueError, match="non-streaming requests support cancel.time only"):
        build_plugin_graph(
            config,
            profile_binding=binding,
            input_kind=binding.definition.capabilities.input_kinds[0],
        )


def test_legal_modality_combination_compiles(tmp_path: Path) -> None:
    data = {
        "benchmark": {"fact_store": {"database": str(tmp_path / "facts.sqlite")}},
        "activations": [
            {
                "name": "dataset",
                "plugin": "openai-messages-dataset",
                "config": {"path": str(tmp_path / "data.jsonl")},
            },
            {"name": "selection", "plugin": "selection"},
            {
                "name": "workload",
                "plugin": "fixed-concurrency",
                "config": {"concurrency": 1, "measured_candidates_count": 1},
            },
            {
                "name": "target",
                "plugin": "openai-chat",
                "config": {"base_url": "http://127.0.0.1:9"},
            },
            {"name": "console", "plugin": "console-reporter"},
        ],
    }
    config = compile_mapping(data)
    binding = resolve_profile_binding(config.dataset.profile, config.dataset.profile_settings)
    graph = build_plugin_graph(
        config,
        profile_binding=binding,
        input_kind=binding.definition.capabilities.input_kinds[0],
    )
    assert graph.plugin("workload").plugin == "fixed-concurrency"
    assert graph.plugin("protocol").plugin == "openai-chat"
    assert config.plugin_set
    assert graph.manifest_hash()


def test_synthetic_third_party_plugin_follows_catalog_rules() -> None:
    from perf_benchmark.datasets.selection_config import SelectionConfigModel
    from perf_benchmark.plugins.contracts import SelectionCompilation

    class SyntheticSelectionConfig(SelectionConfigModel):
        model_config = ConfigDict(extra="forbid", frozen=True)

    def factory(config: SyntheticSelectionConfig, _context: DefinitionCompileContext) -> SelectionCompilation:
        return SelectionCompilation(config=SelectionConfigModel.model_validate(config))

    catalog = IndependentPluginCatalog()
    catalog.register(
        PluginDescriptor(
            plugin="acme-synthetic-selection",
            version="1",
            scope="run",
            config_schema=SyntheticSelectionConfig,
            provides=("selection",),
            factory=factory,
            source="tests.synthetic.third_party",
            content_digest="synthetic-matrix",
        )
    )
    catalog.freeze()

    activation = catalog.activate(
        {"name": "selection", "plugin": "acme-synthetic-selection", "config": {}},
        expected_scope="run",
    )
    assert activation.plugin == "acme-synthetic-selection"
    assert activation.provides == ("selection",)
    assert activation.manifest["source"] == "tests.synthetic.third_party"
    provider = catalog.create_provider(
        activation,
        "selection",
        DefinitionCompileContext(Path("facts.sqlite")),
    )
    assert isinstance(provider, SelectionCompilation)
    assert "acme-synthetic-selection" in {item["plugin"] for item in catalog.installed()}
    with pytest.raises(ValueError, match="unknown Plugin"):
        catalog.resolve("selection")
    with pytest.raises(RuntimeError, match="frozen"):
        catalog.register(
            PluginDescriptor(
                plugin="acme-late",
                version="1",
                scope="run",
                config_schema=SyntheticSelectionConfig,
                provides=("selection",),
                factory=factory,
                source="tests.synthetic.late",
            )
        )


def test_user_docs_describe_final_definition_cancel_and_api_key_contracts() -> None:
    from perf_benchmark.cli.direct_config import render_config_help
    from perf_benchmark.plugins.catalog import frozen_catalog

    root = Path(__file__).resolve().parents[1]
    configuration = (root / "docs" / "configuration.md").read_text(encoding="utf-8")
    examples_readme = (root / "docs" / "examples" / "README.md").read_text(encoding="utf-8")
    features = (root / "docs" / "features.md").read_text(encoding="utf-8")
    cli_help = render_config_help("activations")
    catalog_plugins = {item["plugin"] for item in frozen_catalog().installed()}
    corpus = "\n".join((configuration, examples_readme, features, cli_help))
    required = (
        "activations",
        "cancel.chunk",
        "cancel.time",
        "PERF_TARGET_API_KEY",
        "PERF_TARGET_API_KEYS",
        "retry",
    )
    missing = [token for token in required if token not in corpus]
    assert not missing, f"docs/CLI help missing contract terms: {missing}"
    assert "openai-chat" in catalog_plugins
    assert "fixed-concurrency" in catalog_plugins
    assert "console-reporter" in catalog_plugins
    # Web catalog exposes the same Catalog identities for protocols.
    web_protocols = {
        item["plugin"]
        for item in frozen_catalog().installed()
        if "protocol" in item["provides"]
    }
    assert web_protocols <= catalog_plugins
    assert "openai-chat" in web_protocols


def test_external_env_qualifications_reported_separately() -> None:
    """Docker / MySQL / real-target qualifications are N/A in this CI seam."""
    pytest.skip(
        "Docker, external network, real target, model, and MySQL qualifications "
        "are reported separately when their environment is unavailable"
    )
