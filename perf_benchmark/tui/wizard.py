"""Catalog-guided Benchmark Definition wizard for the TUI Host."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel
from rich.panel import Panel
from rich.text import Text

from perf_benchmark.config.benchmark_definition import compile_mapping
from perf_benchmark.config.models import EffectiveConfig
from perf_benchmark.plugins.catalog import PluginDescriptor, frozen_catalog
from perf_benchmark.plugins.dataset.common import BoundSourceDatasetFactory

DEFAULT_SAVE_PATH = "benchmark.yaml"
DEFAULT_DATASET_PATH = "data/requests.jsonl"
DEFAULT_FACT_STORE = "results/benchmark.db"
DEFAULT_BASE_URL = "http://127.0.0.1:8000"
DEFAULT_MODEL = "your-model"
DEFAULT_SEED = 2024

RECOMMENDED_PLUGINS = {
    "dataset": ("openai-messages-dataset",),
    "selection": ("selection",),
    "workload": ("fixed-concurrency",),
    "protocol": ("openai-chat",),
}

DELIVERY_CONTRACTS = frozenset({"exporter", "reporter", "result-sink"})
EXCLUDED_CONTRACTS = frozenset(
    {
        "loader",
        "telemetry",
        "analyzer",
        "client-health",
        "target-diagnostics",
        "host-telemetry",
    }
)

_SLOT_NAMES = {
    "dataset": "corpus",
    "selection": "select",
    "workload": "load",
    "protocol": "api",
}

DEFAULT_GENERATION = {
    "kind": "tokenizer-random",
    "input_kind": "chat",
    "count": 200,
    "input_tokens": {"distribution": "constant", "value": 128},
    "requested_output_tokens": {"distribution": "constant", "value": 128},
}

_SCALAR_DEFAULTS = {
    "path": DEFAULT_DATASET_PATH,
    "concurrency": "8",
    "measured_candidates_count": "200",
    "request_rate": "8",
    "max_in_flight_requests": "32",
    "active_sessions": "16",
    "max_active_sessions": "16",
    "base_url": DEFAULT_BASE_URL,
    "model": DEFAULT_MODEL,
    "output": "results/report.html",
}

_OBJECT_DEFAULTS: dict[str, object] = {
    "think_time": {"kind": "fixed", "seconds": 0.5},
    "session_admission": {
        "kind": "weighted-ready-vs-new",
        "ready_weight": 1,
        "new_session_weight": 1,
    },
    "generation": DEFAULT_GENERATION,
    "tokenizer": {"path": "/models/tokenizer"},
}


@dataclass(frozen=True, slots=True)
class WizardStep:
    id: str
    contract: str
    title: str
    prompt: str
    kind: str
    yaml_path: str
    options: tuple[tuple[str, str], ...] = ()
    default: str | None = None
    meaning: str | None = None
    required: bool = True
    allow_custom: bool = False


@dataclass
class WizardState:
    dataset_plugin: str = ""
    dataset_config: dict[str, Any] = field(default_factory=dict)
    selection_plugin: str = "selection"
    selection_config: dict[str, Any] = field(default_factory=dict)
    workload_plugin: str = ""
    workload_config: dict[str, Any] = field(default_factory=dict)
    protocol_plugin: str = ""
    protocol_config: dict[str, Any] = field(default_factory=dict)
    fact_store: str = DEFAULT_FACT_STORE
    seed: int = DEFAULT_SEED
    delivery_plugin: str = "none"
    delivery_config: dict[str, Any] = field(default_factory=dict)
    kept_deliveries: list[dict[str, Any]] = field(default_factory=list)


def catalog_descriptors(contract: str) -> tuple[PluginDescriptor, ...]:
    """Installed Plugins for one Host Contract. Loader Plugins are never listed."""

    catalog = frozen_catalog()
    found: list[PluginDescriptor] = []
    for item in catalog.installed():
        provides = tuple(item["provides"])
        if contract not in provides:
            continue
        if EXCLUDED_CONTRACTS.intersection(provides):
            continue
        found.append(catalog.resolve(str(item["plugin"])))
    recommended = RECOMMENDED_PLUGINS.get(contract, ())
    preferred = [item for item in found if item.plugin in recommended]
    preferred.sort(key=lambda item: recommended.index(item.plugin))
    rest = sorted(
        (item for item in found if item.plugin not in recommended),
        key=lambda item: item.plugin,
    )
    return tuple(preferred + rest)


def delivery_descriptors() -> tuple[PluginDescriptor, ...]:
    catalog = frozen_catalog()
    found: list[PluginDescriptor] = []
    for item in catalog.installed():
        provides = tuple(item["provides"])
        if not DELIVERY_CONTRACTS.intersection(provides):
            continue
        if EXCLUDED_CONTRACTS.intersection(provides):
            continue
        found.append(catalog.resolve(str(item["plugin"])))
    return tuple(sorted(found, key=lambda item: item.plugin))


def _plugin_options(contract: str) -> tuple[tuple[str, str], ...]:
    options: list[tuple[str, str]] = []
    recommended = RECOMMENDED_PLUGINS.get(contract, ())
    for descriptor in catalog_descriptors(contract):
        contracts = ", ".join(descriptor.provides)
        mark = " [recommended]" if descriptor.plugin in recommended[:1] else ""
        options.append((descriptor.plugin, f"provides {contracts}{mark}"))
    return tuple(options)


def _resolve(plugin: str) -> PluginDescriptor:
    return frozen_catalog().resolve(plugin)


def _is_source_dataset(plugin: str) -> bool:
    return isinstance(_resolve(plugin).factory, BoundSourceDatasetFactory)


def wizard_steps(state: WizardState) -> list[WizardStep]:
    """Rebuild remaining path from current Plugin choices (Catalog-backed)."""

    steps = [
        WizardStep(
            id="dataset",
            contract="dataset",
            title="Dataset Plugin",
            prompt="Select the Dataset Plugin. Profile is bound to this identity.",
            kind="pick",
            yaml_path="activations[corpus].plugin",
            options=_plugin_options("dataset"),
            default=state.dataset_plugin or None,
            meaning="Loader Plugins stay auto-dispatched; never pick a physical format Plugin",
        )
    ]
    if state.dataset_plugin:
        steps.extend(_dataset_config_steps(state))
    steps.append(
        WizardStep(
            id="selection",
            contract="selection",
            title="Selection Plugin",
            prompt="Selection is an exclusive required Activation; config may be empty.",
            kind="pick",
            yaml_path="activations[select].plugin",
            options=_plugin_options("selection"),
            default=state.selection_plugin or "selection",
            meaning="plugin: selection · config: {} is enough for a compiling Definition",
        )
    )
    steps.append(
        WizardStep(
            id="workload",
            contract="workload",
            title="Workload Plugin",
            prompt="Select the unique Workload Plugin.",
            kind="pick",
            yaml_path="activations[load].plugin",
            options=_plugin_options("workload"),
            default=state.workload_plugin or None,
        )
    )
    if state.workload_plugin:
        steps.extend(_schema_field_steps(state, "workload", state.workload_plugin))
    steps.append(
        WizardStep(
            id="protocol",
            contract="protocol",
            title="Protocol Plugin",
            prompt="Select the unique Protocol Plugin.",
            kind="pick",
            yaml_path="activations[api].plugin",
            options=_plugin_options("protocol"),
            default=state.protocol_plugin or None,
        )
    )
    if state.protocol_plugin:
        steps.extend(_schema_field_steps(state, "protocol", state.protocol_plugin))
        if "model" not in {
            step.id.removeprefix("protocol.") for step in steps if step.contract == "protocol"
        }:
            steps.append(
                WizardStep(
                    id="protocol.model",
                    contract="protocol",
                    title="model",
                    prompt="Model name (may be empty until preflight).",
                    kind="field",
                    yaml_path="activations[api].config.model",
                    default=str(state.protocol_config.get("model") or DEFAULT_MODEL),
                    required=False,
                )
            )
    steps.append(
        WizardStep(
            id="fact_store",
            contract="benchmark",
            title="fact_store.database",
            prompt="Chassis SQLite Fact Store path.",
            kind="field",
            yaml_path="benchmark.fact_store.database",
            default=state.fact_store or DEFAULT_FACT_STORE,
            meaning="seed defaults to 2024; quality/slo/stop stay Chassis defaults",
        )
    )
    extra_opts: list[tuple[str, str]] = [("none", "no Delivery Plugin [recommended]")]
    if state.kept_deliveries:
        extra_opts.insert(
            0,
            (
                "keep",
                f"keep YAML Delivery Activations ({len(state.kept_deliveries)}) [current]",
            ),
        )
    extra_opts.extend(
        (item.plugin, f"provides {', '.join(item.provides)}") for item in delivery_descriptors()
    )
    steps.append(
        WizardStep(
            id="delivery",
            contract="delivery",
            title="Optional Delivery Plugins",
            prompt="Exporter / reporter / sink Activations are opt-in (0..N).",
            kind="pick",
            yaml_path="activations[]",
            options=tuple(extra_opts),
            default=state.delivery_plugin or "none",
            required=False,
            meaning="Loader and Observation Plugins are not selected here",
        )
    )
    if state.delivery_plugin not in {"", "none", "keep"}:
        steps.extend(_schema_field_steps(state, "delivery", state.delivery_plugin))
    return steps


def _dataset_config_steps(state: WizardState) -> list[WizardStep]:
    plugin = state.dataset_plugin
    if _is_source_dataset(plugin):
        return [
            WizardStep(
                id="dataset.path",
                contract="dataset",
                title="path",
                prompt="Dataset path (relative to the YAML directory, or a Hub locator).",
                kind="field",
                yaml_path="activations[corpus].config.path",
                default=str(state.dataset_config.get("path") or DEFAULT_DATASET_PATH),
                meaning="Profile stays bound to the Dataset Plugin identity",
            )
        ]
    return [
        WizardStep(
            id="dataset.tokenizer.path",
            contract="dataset",
            title="tokenizer.path",
            prompt="Tokenizer path for generated-dataset.",
            kind="field",
            yaml_path="activations[corpus].config.tokenizer.path",
            default=str(
                (state.dataset_config.get("tokenizer") or {}).get("path")
                or "/models/tokenizer"
            ),
            meaning="generation defaults to tokenizer-random chat; path/profile stay unset",
        )
    ]


def _schema_field_steps(state: WizardState, contract: str, plugin: str) -> list[WizardStep]:
    descriptor = _resolve(plugin)
    schema = descriptor.config_schema
    if not isinstance(schema, type) or not issubclass(schema, BaseModel):
        return []
    config = _config_for(state, contract)
    prefix = {"dataset": "corpus", "workload": "load", "protocol": "api", "delivery": plugin}
    slot = prefix.get(contract, contract)
    steps: list[WizardStep] = []
    skip = {"path"} if contract == "dataset" else set()
    if contract == "dataset":
        skip.update({"generation", "tokenizer"})
    if contract == "protocol":
        skip.add("endpoint")
    for name, info in schema.model_fields.items():
        if name in skip or not info.is_required():
            continue
        if name in _OBJECT_DEFAULTS and name not in {"generation", "tokenizer"}:
            current = config.get(name)
            default = _dump_scalar(current) if current is not None else _dump_scalar(_OBJECT_DEFAULTS[name])
            steps.append(
                WizardStep(
                    id=f"{contract}.{name}",
                    contract=contract,
                    title=name,
                    prompt=f"{plugin} {name}",
                    kind="field",
                    yaml_path=f"activations[{slot}].config.{name}",
                    default=default,
                )
            )
            continue
        current = config.get(name)
        default = (
            _dump_scalar(current)
            if current not in {None, ""}
            else _SCALAR_DEFAULTS.get(name, "")
        )
        steps.append(
            WizardStep(
                id=f"{contract}.{name}",
                contract=contract,
                title=name,
                prompt=f"{plugin} {name}",
                kind="field",
                yaml_path=f"activations[{slot}].config.{name}",
                default=default or None,
            )
        )
    return steps


def _config_for(state: WizardState, contract: str) -> dict[str, Any]:
    if contract == "dataset":
        return state.dataset_config
    if contract == "workload":
        return state.workload_config
    if contract == "protocol":
        return state.protocol_config
    if contract == "delivery":
        return state.delivery_config
    return {}


def wizard_current_value(state: WizardState, step_id: str) -> str | None:
    values: dict[str, Any] = {
        "dataset": state.dataset_plugin,
        "dataset.path": state.dataset_config.get("path"),
        "dataset.tokenizer.path": (state.dataset_config.get("tokenizer") or {}).get("path"),
        "selection": state.selection_plugin,
        "workload": state.workload_plugin,
        "protocol": state.protocol_plugin,
        "fact_store": state.fact_store,
        "delivery": state.delivery_plugin,
        "protocol.model": state.protocol_config.get("model"),
    }
    if step_id.startswith("workload."):
        values[step_id] = state.workload_config.get(step_id.split(".", 1)[1])
    elif step_id.startswith("protocol."):
        values[step_id] = state.protocol_config.get(step_id.split(".", 1)[1])
    elif step_id.startswith("delivery."):
        values[step_id] = state.delivery_config.get(step_id.split(".", 1)[1])
    raw = values.get(step_id)
    if raw in {None, ""}:
        return None
    return _dump_scalar(raw)


def apply_wizard_value(state: WizardState, step: WizardStep, value: str) -> None:
    parsed = _parse_value(value)
    if step.id == "dataset":
        previous = state.dataset_plugin
        state.dataset_plugin = str(value)
        if _is_source_dataset(state.dataset_plugin):
            path = state.dataset_config.get("path") or DEFAULT_DATASET_PATH
            if previous and not _is_source_dataset(previous):
                path = DEFAULT_DATASET_PATH
            state.dataset_config = {"path": path}
        else:
            tokenizer = state.dataset_config.get("tokenizer") or dict(_OBJECT_DEFAULTS["tokenizer"])
            state.dataset_config = {
                "generation": dict(DEFAULT_GENERATION),
                "tokenizer": dict(tokenizer) if isinstance(tokenizer, Mapping) else {"path": str(tokenizer)},
            }
        return
    if step.id == "dataset.path":
        state.dataset_config["path"] = str(value).strip()
        return
    if step.id == "dataset.tokenizer.path":
        tokenizer = dict(state.dataset_config.get("tokenizer") or {})
        tokenizer["path"] = str(value).strip()
        state.dataset_config["tokenizer"] = tokenizer
        state.dataset_config.setdefault("generation", dict(DEFAULT_GENERATION))
        return
    if step.id == "selection":
        state.selection_plugin = str(value)
        return
    if step.id == "workload":
        if state.workload_plugin != value:
            state.workload_config = {}
        state.workload_plugin = str(value)
        return
    if step.id == "protocol":
        if state.protocol_plugin != value:
            kept_url = state.protocol_config.get("base_url")
            kept_model = state.protocol_config.get("model")
            state.protocol_config = {}
            if kept_url:
                state.protocol_config["base_url"] = kept_url
            if kept_model:
                state.protocol_config["model"] = kept_model
        state.protocol_plugin = str(value)
        return
    if step.id == "fact_store":
        state.fact_store = str(value).strip()
        return
    if step.id == "delivery":
        state.delivery_plugin = str(value)
        if value in {"none", "keep"}:
            state.delivery_config = {}
        return
    if step.id.startswith("workload."):
        state.workload_config[step.id.split(".", 1)[1]] = parsed
        return
    if step.id.startswith("protocol."):
        state.protocol_config[step.id.split(".", 1)[1]] = parsed
        return
    if step.id.startswith("delivery."):
        state.delivery_config[step.id.split(".", 1)[1]] = parsed


def definition_mapping(state: WizardState) -> dict[str, Any]:
    activations: list[dict[str, Any]] = [
        {
            "name": _SLOT_NAMES["dataset"],
            "plugin": state.dataset_plugin,
            "config": _plain(state.dataset_config),
        },
        {
            "name": _SLOT_NAMES["selection"],
            "plugin": state.selection_plugin,
            "config": _plain(state.selection_config),
        },
        {
            "name": _SLOT_NAMES["workload"],
            "plugin": state.workload_plugin,
            "config": _plain(state.workload_config),
        },
        {
            "name": _SLOT_NAMES["protocol"],
            "plugin": state.protocol_plugin,
            "config": _plain(state.protocol_config),
        },
    ]
    if state.delivery_plugin == "keep":
        activations.extend(_plain(item) for item in state.kept_deliveries)
    elif state.delivery_plugin not in {"", "none"}:
        activations.append(
            {
                "name": state.delivery_plugin,
                "plugin": state.delivery_plugin,
                "config": _plain(state.delivery_config),
            }
        )
    return {
        "benchmark": {
            "seed": state.seed,
            "fact_store": {"database": state.fact_store},
        },
        "activations": activations,
    }


def definition_yaml(state: WizardState) -> str:
    return yaml.safe_dump(definition_mapping(state), sort_keys=False, allow_unicode=True)


def compile_wizard_definition(state: WizardState) -> EffectiveConfig:
    return compile_mapping(definition_mapping(state))


def hydrate_wizard(config: EffectiveConfig) -> WizardState:
    state = WizardState(
        fact_store=str(config.results.database),
        seed=int(config.seed),
    )
    kept: list[dict[str, Any]] = []
    for item in config.plugin_set:
        provides = tuple(item.get("provides") or ())
        plugin = str(item["plugin"])
        payload = {
            "name": item.get("name") or plugin,
            "plugin": plugin,
            "config": _plain(item.get("config") or {}),
        }
        if "dataset" in provides:
            state.dataset_plugin = plugin
            state.dataset_config = dict(payload["config"])
        elif "selection" in provides:
            state.selection_plugin = plugin
            state.selection_config = dict(payload["config"])
        elif "workload" in provides:
            state.workload_plugin = plugin
            state.workload_config = dict(payload["config"])
        elif "protocol" in provides:
            state.protocol_plugin = plugin
            state.protocol_config = dict(payload["config"])
        elif DELIVERY_CONTRACTS.intersection(provides):
            kept.append(payload)
    if kept:
        state.kept_deliveries = kept
        state.delivery_plugin = "keep"
    return state


def resolve_save_path(
    requested: str | None, *, opened_config: str | None
) -> Path:
    if requested:
        return Path(requested)
    candidate = Path(DEFAULT_SAVE_PATH)
    if opened_config and _same_path(candidate, Path(opened_config)):
        raise ValueError(
            "/save would overwrite the opened --config file; pass that path explicitly"
        )
    return candidate


def render_wizard_ask(step: WizardStep, *, index: int, total: int) -> Panel:
    body = Text.assemble(
        (step.title, "bold cyan"),
        ("\n", ""),
        (step.prompt, "bold"),
    )
    if step.meaning:
        body.append("\n")
        body.append(step.meaning, style="yellow")
    body.append("\n")
    body.append(step.yaml_path, style="dim")
    if step.kind == "field" and step.default:
        body.append("\n")
        body.append(f"default: {step.default}", style="dim")
    body.append("\n")
    if step.kind == "pick":
        body.append("↑↓ or 1 2 3  ·  Enter to confirm  ·  /back", style="dim")
    else:
        body.append("type a value  ·  Enter keeps default  ·  /back", style="dim")
    return Panel(
        body,
        title=f"ask {index + 1}/{total} · {step.contract}",
        border_style="cyan",
        padding=(0, 1),
    )


def render_wizard_fact(step: WizardStep, value: str) -> Panel:
    desc = next((item for key, item in step.options if key == value), "")
    body = Text.assemble(
        (step.yaml_path, "dim"),
        ("\n", ""),
        (value, "bold green"),
    )
    if desc:
        body.append("\n")
        body.append(desc, style="dim")
    return Panel(
        body,
        title=f"{step.title}",
        subtitle=step.contract,
        border_style="green",
        padding=(0, 1),
    )


def _parse_value(raw: str) -> Any:
    text = raw.strip()
    if not text:
        return text
    try:
        loaded = yaml.safe_load(text)
    except yaml.YAMLError:
        return text
    return text if loaded is None else loaded


def _dump_scalar(value: Any) -> str:
    if isinstance(value, Mapping):
        dumped = yaml.safe_dump(dict(value), sort_keys=False, allow_unicode=True).strip()
        return dumped
    if isinstance(value, Path):
        return str(value)
    return str(value)


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    return value


def _same_path(left: Path, right: Path) -> bool:
    try:
        return left.expanduser().resolve() == right.expanduser().resolve()
    except OSError:
        return str(left) == str(right)
