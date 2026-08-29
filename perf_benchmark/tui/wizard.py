"""Catalog-guided Benchmark Definition wizard for the TUI Host."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from types import UnionType
from typing import Annotated, Any, Literal, Union, get_args, get_origin

import yaml
from pydantic import BaseModel, TypeAdapter, ValidationError
from rich.panel import Panel
from rich.text import Text

from perf_benchmark.config.benchmark_definition import compile_mapping
from perf_benchmark.config.models import EffectiveConfig
from perf_benchmark.plugins.host.catalog import PluginDescriptor, frozen_catalog
from perf_benchmark.plugins.dataset.contract import SourceDatasetPlugin
from perf_benchmark.plugins.host.dataset_aliases import (
    dataset_plugin_for_alias,
    dataset_profile_used_as_locator,
)
from perf_benchmark.tui.completion import composer_slash_command, slash_skills_matching

DEFAULT_SAVE_PATH = "benchmark.yaml"
DEFAULT_DATASET_PATH = "data/requests.jsonl"
DEFAULT_FACT_STORE = "results/benchmark.db"
DEFAULT_BASE_URL = "http://127.0.0.1:8000"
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

_FIELD_COPY: dict[str, tuple[str, str]] = {
    "concurrency": (
        "In-flight requests held by this Workload (the load knob).",
        "Not the trial size. measured_candidates_count is how many samples to collect. "
        "YAML may use a unique list such as [1, 2, 4] for a fixed sweep.",
    ),
    "measured_candidates_count": (
        "How many measured samples this trial collects.",
        "Not concurrency. Integer count, or xN = N × concurrency (x2 with concurrency 8 measures 16).",
    ),
    "request_rate": (
        "Open-loop arrival rate in requests per second.",
        "How fast to issue requests. Separate from in-flight cap and sample count.",
    ),
    "max_in_flight_requests": (
        "Cap on requests allowed in flight at once.",
        "Backpressure limit for this Workload. Separate from sample count.",
    ),
    "active_sessions": (
        "How many Sessions stay active at once.",
        "Session-capacity load knob. Separate from how many samples to collect.",
    ),
    "max_active_sessions": (
        "Cap on Sessions allowed active at once.",
        "Backpressure limit for this Workload. Separate from sample count.",
    ),
    "base_url": (
        "Target base URL for this Protocol Plugin.",
        "Host and port of the model service, without the endpoint path.",
    ),
    "model": (
        "Model id for this Protocol Plugin. May be empty.",
        "Enter keeps empty. Preflight can fill it later.",
    ),
    "output": (
        "Output path for this Delivery Plugin.",
        "Relative to the YAML directory unless absolute.",
    ),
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
    multi: bool = False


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
    delivery_plugins: list[str] = field(default_factory=list)
    delivery_configs: dict[str, dict[str, Any]] = field(default_factory=dict)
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
        profile = _plugin_profile(descriptor.plugin)
        if profile:
            options.append((descriptor.plugin, f"profile {profile}{mark}"))
        else:
            options.append((descriptor.plugin, f"provides {contracts}{mark}"))
    return tuple(options)


def _plugin_profile(plugin: str) -> str | None:
    try:
        profile = getattr(_resolve(plugin).factory, "profile", None)
    except ValueError:
        return None
    if profile in {None, ""}:
        return None
    return str(profile)


def pick_option_label(value: str) -> str:
    """Human label for a pick option: bound Dataset Profile when the Plugin has one."""

    return _plugin_profile(value) or value


def pick_option_text(value: str, desc: str) -> str:
    """Render a pick row. Dataset Plugins show bound Profile first; id stays the value."""

    label = pick_option_label(value)
    recommended = " [recommended]" if "[recommended]" in desc else ""
    if label != value:
        return f"{label}  —  {value}{recommended}"
    if desc:
        return f"{value}  —  {desc}"
    return value


def catalog_dataset_plugin(alias: str) -> str | None:
    """Resolve a typed name to an installed Dataset Plugin (plugin id or bound Profile)."""

    return dataset_plugin_for_alias(alias)


def _dataset_path_plugin_alias(raw: str) -> str | None:
    """Bare names that match an installed Dataset Plugin/Profile are not source paths."""

    return dataset_profile_used_as_locator(raw)


def looks_like_source_locator(raw: str) -> bool:
    """True for file/Hub locators, false for Profile names and slash skills.

    ``/Users/me/open_qa.jsonl`` is a path. ``openqa`` is a Dataset Profile.
    ``/back`` is a command even though ``Path('/back').is_absolute()``.
    """

    text = raw.strip()
    if not text:
        return False
    if composer_slash_command(text) is not None or slash_skills_matching(text):
        return False
    if dataset_plugin_for_alias(text) or dataset_profile_used_as_locator(text):
        return False
    normalized = text.replace("\\", "/")
    if "://" in normalized or normalized.startswith(
        ("hf:", "huggingface:", "modelscope:", "~/", "./", "../")
    ):
        return True
    path = Path(text)
    if path.suffix or path.is_absolute():
        return True
    parts = [item for item in path.parts if item not in {".", ""}]
    return len(parts) > 1


def schema_choice_options(
    annotation: object,
) -> tuple[tuple[tuple[str, str], ...], bool] | None:
    """Pick options from a Plugin schema annotation (Literal / Enum), not a handwritten list.

    Returns (options, allow_custom). None when the field is open-ended (path, int, …).
    Mixed unions such as `int | Literal['unlimited']` set allow_custom True.
    """

    literals: list[str] = []
    enums: list[tuple[str, str]] = []
    has_open = False

    def walk(ann: object) -> None:
        nonlocal has_open
        origin = get_origin(ann)
        if origin is Annotated:
            args = get_args(ann)
            if args:
                walk(args[0])
            return
        if origin is Literal:
            for arg in get_args(ann):
                if arg is None:
                    continue
                literals.append(str(arg))
            return
        if origin in {Union, UnionType}:
            for arg in get_args(ann):
                if arg is type(None):
                    continue
                walk(arg)
            return
        if isinstance(ann, type) and issubclass(ann, Enum):
            for member in ann:
                enums.append((str(member.value), member.name.replace("_", "-").lower()))
            return
        has_open = True

    walk(annotation)
    choices: list[tuple[str, str]] = []
    seen: set[str] = set()
    for value, desc in enums:
        if value not in seen:
            seen.add(value)
            choices.append((value, desc))
    for value in literals:
        if value not in seen:
            seen.add(value)
            choices.append((value, ""))
    if not choices:
        return None
    return tuple(choices), has_open


def options_matching(
    query: str, options: tuple[tuple[str, str], ...]
) -> tuple[tuple[str, str], ...]:
    """Filter pick options by typed query: id/label prefix, then substring, then description."""

    text = query.strip()
    if not text:
        return options
    folded = text.casefold()
    prefix: list[tuple[str, str]] = []
    in_id: list[tuple[str, str]] = []
    in_desc: list[tuple[str, str]] = []
    for value, desc in options:
        labels = {value.casefold(), pick_option_label(value).casefold()}
        if any(label.startswith(folded) for label in labels):
            prefix.append((value, desc))
        elif any(folded in label for label in labels):
            in_id.append((value, desc))
        elif folded in desc.casefold():
            in_desc.append((value, desc))
    return tuple(prefix + in_id + in_desc)


def parse_delivery_choice(value: str) -> list[str]:
    parts = [item.strip() for item in value.split(",") if item.strip() and item.strip() != "none"]
    if not parts:
        return []
    if parts == ["keep"]:
        return ["keep"]
    return [item for item in parts if item != "keep"]


def _delivery_choice(plugins: list[str]) -> str:
    return ",".join(plugins) if plugins else "none"


def _resolve(plugin: str) -> PluginDescriptor:
    return frozen_catalog().resolve(plugin)


def _is_source_dataset(plugin: str) -> bool:
    return isinstance(_resolve(plugin).factory, SourceDatasetPlugin)


def wizard_steps(state: WizardState) -> list[WizardStep]:
    """Rebuild remaining path from current Plugin choices (Catalog-backed)."""

    steps = [
        WizardStep(
            id="dataset",
            contract="dataset",
            title="Dataset Plugin",
            prompt="Select the Dataset Plugin. Profiles are bound 1:1 and listed from installed Plugins.",
            kind="pick",
            yaml_path="activations[corpus].plugin",
            options=_plugin_options("dataset"),
            default=state.dataset_plugin or None,
            meaning="Type to search. Next step is a file or Hub path, not the Profile name.",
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
            prompt="Select how load is applied. Parameters such as concurrency come next.",
            kind="pick",
            yaml_path="activations[load].plugin",
            options=_plugin_options("workload"),
            default=state.workload_plugin or None,
            meaning="Plugin = load model · concurrency = in-flight for fixed-concurrency, not a second Workload",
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
            current_model = state.protocol_config.get("model")
            steps.append(
                WizardStep(
                    id="protocol.model",
                    contract="protocol",
                    title="model",
                    prompt="Model id. May be empty.",
                    kind="field",
                    yaml_path="activations[api].config.model",
                    default=(
                        str(current_model) if current_model not in {None, ""} else None
                    ),
                    required=False,
                    meaning="Enter keeps empty. Preflight can fill it later.",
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
    extra_opts: list[tuple[str, str]] = []
    if state.kept_deliveries:
        extra_opts.append(
            (
                "keep",
                f"keep YAML Delivery Activations ({len(state.kept_deliveries)}) [current]",
            )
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
            default=_delivery_choice(state.delivery_plugins),
            required=False,
            multi=True,
            meaning="space toggles · Enter submits · empty selection is none",
        )
    )
    for plugin in state.delivery_plugins:
        if plugin not in {"", "none", "keep"}:
            steps.extend(_schema_field_steps(state, "delivery", plugin))
    return steps


def _dataset_config_steps(state: WizardState) -> list[WizardStep]:
    plugin = state.dataset_plugin
    if _is_source_dataset(plugin):
        return [
            WizardStep(
                id="dataset.path",
                contract="dataset",
                title="path",
                prompt="Dataset path (file, directory, or Hub locator). Not a Profile name.",
                kind="field",
                yaml_path="activations[corpus].config.path",
                default=str(state.dataset_config.get("path") or DEFAULT_DATASET_PATH),
                meaning="Profile is already bound to the Dataset Plugin. Type /back to pick a different Profile.",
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
    config = _config_for(state, contract, plugin)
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
        step_id = f"delivery.{plugin}.{name}" if contract == "delivery" else f"{contract}.{name}"
        prompt, meaning = _FIELD_COPY.get(name, (f"{plugin} {name}", None))
        yaml_path = f"activations[{slot}].config.{name}"
        current = config.get(name)
        closed = schema_choice_options(info.annotation)
        if closed is not None:
            options, allow_custom = closed
            if not allow_custom:
                default = (
                    _dump_scalar(current)
                    if current not in {None, ""}
                    else _SCALAR_DEFAULTS.get(name, options[0][0] if options else "")
                )
                steps.append(
                    WizardStep(
                        id=step_id,
                        contract=contract,
                        title=name,
                        prompt=prompt,
                        kind="pick",
                        yaml_path=yaml_path,
                        options=options,
                        default=default or None,
                        meaning=meaning,
                        allow_custom=False,
                    )
                )
                continue
        if name in _OBJECT_DEFAULTS and name not in {"generation", "tokenizer"}:
            current = config.get(name)
            default = _dump_scalar(current) if current is not None else _dump_scalar(_OBJECT_DEFAULTS[name])
            steps.append(
                WizardStep(
                    id=step_id,
                    contract=contract,
                    title=name,
                    prompt=prompt,
                    kind="field",
                    yaml_path=f"activations[{slot}].config.{name}",
                    default=default,
                    meaning=meaning,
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
                id=step_id,
                contract=contract,
                title=name,
                prompt=prompt,
                kind="field",
                yaml_path=f"activations[{slot}].config.{name}",
                default=default or None,
                meaning=meaning,
            )
        )
    return steps


def _config_for(state: WizardState, contract: str, plugin: str | None = None) -> dict[str, Any]:
    if contract == "dataset":
        return state.dataset_config
    if contract == "workload":
        return state.workload_config
    if contract == "protocol":
        return state.protocol_config
    if contract == "delivery":
        return state.delivery_configs.get(plugin or "", {})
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
        "delivery": _delivery_choice(state.delivery_plugins),
        "protocol.model": state.protocol_config.get("model"),
    }
    if step_id.startswith("workload."):
        values[step_id] = state.workload_config.get(step_id.split(".", 1)[1])
    elif step_id.startswith("protocol."):
        values[step_id] = state.protocol_config.get(step_id.split(".", 1)[1])
    elif step_id.startswith("delivery.") and step_id != "delivery":
        plugin, _, field = step_id.removeprefix("delivery.").partition(".")
        values[step_id] = state.delivery_configs.get(plugin, {}).get(field)
    raw = values.get(step_id)
    if raw in {None, ""}:
        return None
    return _dump_scalar(raw)


def _step_schema_field(
    state: WizardState, step: WizardStep
) -> tuple[type[BaseModel], str] | None:
    """Map a field step to its Plugin config schema and top-level field name."""

    if step.kind != "field":
        return None
    plugin = ""
    field_name = ""
    if step.id.startswith("workload.") and state.workload_plugin:
        plugin = state.workload_plugin
        field_name = step.id.split(".", 1)[1]
    elif step.id.startswith("protocol.") and state.protocol_plugin:
        plugin = state.protocol_plugin
        field_name = step.id.split(".", 1)[1]
    elif step.id.startswith("delivery.") and step.id != "delivery":
        plugin, _, field_name = step.id.removeprefix("delivery.").partition(".")
    elif step.id == "dataset.path" and state.dataset_plugin:
        plugin = state.dataset_plugin
        field_name = "path"
    if not plugin or not field_name or "." in field_name:
        return None
    schema = _resolve(plugin).config_schema
    if not isinstance(schema, type) or not issubclass(schema, BaseModel):
        return None
    if field_name not in schema.model_fields:
        return None
    return schema, field_name


def validate_wizard_value(state: WizardState, step: WizardStep, value: str) -> str | None:
    """Return a field-local error, or None if this step can accept `value`."""

    if step.id == "dataset.path":
        plugin = _dataset_path_plugin_alias(value)
        if plugin:
            profile = _plugin_profile(plugin) or value.strip()
            return (
                f"{value.strip()} is Dataset Profile {profile} (plugin {plugin}), "
                "not a source path. Type to search Profiles on the Dataset Plugin step. "
                "This field is a file or Hub locator."
            )
    target = _step_schema_field(state, step)
    if target is None:
        return None
    schema, field_name = target
    parsed = _parse_value(value)
    annotation = schema.model_fields[field_name].annotation
    try:
        TypeAdapter(annotation).validate_python(parsed)
    except ValidationError as exc:
        return f"{step.yaml_path}\n{exc}"
    return None


def first_invalid_wizard_index(state: WizardState) -> int | None:
    """Index of the first field whose stored/default value fails schema checks."""

    for index, step in enumerate(wizard_steps(state)):
        current = wizard_current_value(state, step.id) or step.default or ""
        if validate_wizard_value(state, step, current):
            return index
    return None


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
        chosen = parse_delivery_choice(value)
        state.delivery_plugins = chosen
        if not chosen or chosen == ["keep"]:
            if not chosen:
                state.delivery_configs = {}
        else:
            state.delivery_configs = {
                plugin: dict(config)
                for plugin, config in state.delivery_configs.items()
                if plugin in chosen
            }
        return
    if step.id.startswith("workload."):
        state.workload_config[step.id.split(".", 1)[1]] = parsed
        return
    if step.id.startswith("protocol."):
        state.protocol_config[step.id.split(".", 1)[1]] = parsed
        return
    if step.id.startswith("delivery."):
        plugin, _, field = step.id.removeprefix("delivery.").partition(".")
        if field:
            state.delivery_configs.setdefault(plugin, {})[field] = parsed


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
    if state.delivery_plugins == ["keep"]:
        activations.extend(_plain(item) for item in state.kept_deliveries)
    else:
        for plugin in state.delivery_plugins:
            activations.append(
                {
                    "name": plugin,
                    "plugin": plugin,
                    "config": _plain(state.delivery_configs.get(plugin) or {}),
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
        state.delivery_plugins = ["keep"]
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


def render_wizard_ask(
    step: WizardStep, *, index: int, total: int, filled: str | None = None
) -> Panel:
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
    shown = filled if filled is not None else step.default
    if step.kind == "field" and shown:
        body.append("\n")
        body.append(shown, style="bold")
    body.append("\n")
    if step.kind == "pick":
        if step.multi:
            body.append(
                "space to toggle  ·  Enter submits (none if empty)  ·  type to search  ·  /back",
                style="dim",
            )
        else:
            body.append("type to search  ·  ↑↓ or 1 2 3  ·  Enter to confirm  ·  /back", style="dim")
    elif shown:
        body.append("type to replace  ·  Enter keeps this  ·  /back", style="dim")
    elif step.required:
        body.append("type a value  ·  /back", style="dim")
    else:
        body.append("Enter keeps empty  ·  type a value  ·  /back", style="dim")
    return Panel(
        body,
        title=f"ask {index + 1}/{total} · {step.contract}",
        border_style="cyan",
        padding=(0, 1),
    )


def render_wizard_fact(step: WizardStep, value: str) -> Panel:
    if step.multi:
        chosen = parse_delivery_choice(value)
        display = "\n".join(chosen) if chosen else "none"
        desc = ""
        if not chosen:
            desc = "no Delivery Plugin [recommended]"
        elif len(chosen) == 1:
            desc = next((item for key, item in step.options if key == chosen[0]), "")
    else:
        display = value if value else "(empty)"
        desc = next((item for key, item in step.options if key == value), "")
    body = Text.assemble(
        (step.yaml_path, "dim"),
        ("\n", ""),
        (display, "bold green"),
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
