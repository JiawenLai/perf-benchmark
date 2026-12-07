"""Discover editable scalar nodes in workbench YAMLs and bind typed form values."""
import asyncio
from dataclasses import dataclass
import math
import os
import re
from pathlib import Path
from urllib.parse import urlsplit
from yaml.tokens import ScalarToken

import aiohttp
import orjson
import yaml

from .redaction import contains_secret
from . import workbench_assets, workbench_datasets
from .workbench_form_fields import DEFAULT_SCENARIO_SEED, MARKERS, RESERVED, duration_seconds, template_field, token_count
from .workbench_methods import option_patches, resolve_method
from .task_records import scenario_header
from .workbench_dataset_fields import registration_fields
from .workbench_dataset_catalog import LOADER, LOADER_OPTIONS, valid_id
from perf_benchmark.core.errors import PluginNotFound
from perf_benchmark.plugins import create_registry
from perf_benchmark.core.observation import ObservationSettings
from perf_benchmark.core.tokenization import ModelTokenizer
from perf_benchmark.core.validation import random_seed, validate_extra_headers
from perf_benchmark.plugins.loader.hf_datasets import local_file_suffixes, validate_local_inputs
from perf_benchmark.runtime.http.request import validate_api_keys

WORK = Path(os.environ.get("PERF_WORKBENCH_WORK_ROOT", "/work")).resolve()
EXECUTOR = "/pipeline/executor/settings/"
BASE_URL = EXECUTOR + "base_url"
API_KEY = EXECUTOR + "api_key"
MODEL = EXECUTOR + "model"
_MODEL_CATALOG_PLUGINS = ("openai-chat", "openai-completions", "openai-embeddings", "openai-responses", "rerank")
DATASET = "/pipeline/loader/settings/data_files"
SAVED_DATASET = "/pipeline/loader/settings/dataset"
TOKENIZER = "/pipeline/normalization/settings/tokenizer_path"
TOKENIZER_FIELDS = {TOKENIZER, "/generate_dataset/model/path"}
SEED_FIELDS = {"/seed", "/generate_dataset/seed"}
KEY_ENV = "PERF_WORKBENCH_RUN_API_KEY"
SCHEDULER = "/pipeline/scheduler/settings/"
MONITOR_SERVICES = {"/observation/targets/engines": "inference", "/observation/targets/gpu": "gpu-exporter"}


INSPECTOR_KEY_ENV = "PERF_WORKBENCH_INSPECTOR_API_KEY"
ENV_REFERENCE = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}")


def inspector_settings(config):
    pipeline = config.get("pipeline") if isinstance(config, dict) else None
    exporter = pipeline.get("exporter") if isinstance(pipeline, dict) else None
    plugins = exporter.get("plugins") if isinstance(exporter, dict) else None
    if isinstance(plugins, list):
        for index, binding in enumerate(plugins):
            if isinstance(binding, dict) and binding.get("plugin") == "response-inspector":
                settings = binding.get("settings", {})
                if not isinstance(settings, dict):
                    raise ValueError("Inspector settings 必须是对象。")
                yield f"/pipeline/exporter/plugins/{index}/settings/", settings


def _source_field_values(mappings, name):
    """Follow aliases and YAML merges, retaining values hidden by an override."""
    pending = list(mappings)
    visited, values = set(), set()
    while pending:
        node = pending.pop()
        if not isinstance(node, yaml.MappingNode) or node in visited:
            continue
        visited.add(node)
        found = False
        for key, value in node.value:
            if key.tag == "tag:yaml.org,2002:merge":
                pending.extend(value.value if isinstance(value, yaml.SequenceNode) else (value,))
            elif key.tag == "tag:yaml.org,2002:str" and key.value == name:
                if found:
                    raise ValueError("共享场景的 YAML 字段名必须唯一。")
                found = True
                values.add(value)
    return values


def _source_inspector_keys(root):
    nodes = {root}
    for field in ("pipeline", "exporter", "plugins"):
        nodes = _source_field_values(nodes, field)
    bindings = {binding for group in nodes if isinstance(group, yaml.SequenceNode) for binding in group.value}
    settings = set()
    for binding in bindings:
        plugins = _source_field_values((binding,), "plugin")
        if any(plugin.value == "response-inspector" for plugin in plugins):
            settings.update(_source_field_values((binding,), "settings"))
    return [node.value if node.tag == "tag:yaml.org,2002:str" else None
            for node in _source_field_values(settings, "apikey")]


def _check_option_service_key(patch):
    settings = {patch}
    for field in ("pipeline", "executor", "settings"):
        settings = _source_field_values(settings, field)
    for credential in _source_field_values(settings, "api_key"):
        markers = (_source_field_values((credential,), "$field")
                   if isinstance(credential, yaml.MappingNode) else {credential})
        if len(markers) != 1:
            raise ValueError("测试方法的 API Key 必须使用表单占位符。")
        marker = next(iter(markers))
        if marker.tag != "tag:yaml.org,2002:str" or marker.value not in ("<| STR |>", "<| STR? |>"):
            raise ValueError("测试方法的 API Key 必须使用表单占位符。")


def _check_inspector_keys(config, keys):
    try:
        target_keys = config["pipeline"]["executor"]["settings"]["api_keys"]
    except (KeyError, TypeError):
        target_keys = []
    target_envs = {KEY_ENV, "PERF_TARGET_API_KEY"}
    if isinstance(target_keys, list):
        target_envs.update(entry["env"] for entry in target_keys
                           if isinstance(entry, dict) and isinstance(entry.get("env"), str))
    for key in keys:
        if key == "<| STR |>":
            continue
        if not isinstance(key, str) or not ENV_REFERENCE.fullmatch(key):
            raise ValueError("共享场景的 Inspector API Key 必须引用环境变量。")
        if key[2:-1] in target_envs:
            raise ValueError("Inspector API Key 必须使用独立于被测服务的密钥。")


def _load_shared_scenario(content, *, parse_error):
    try:
        loader = yaml.SafeLoader(content)
        try:
            root = loader.get_single_node()
            if root is None:
                return None, None
            # Construction flattens merge nodes and keeps only the final value in each dict.
            _source_field_values((root,), "workbench")
            patches = list(option_patches(root).values())
            keys = [key for node in (root, *patches) for key in _source_inspector_keys(node)]
            for node in patches:
                _check_option_service_key(node)
            config = loader.construct_document(root)
            patch_configs = [loader.construct_document(patch) for patch in patches]
        finally:
            loader.dispose()
    except (yaml.YAMLError, ValueError, RecursionError, TypeError, LookupError, OverflowError, AttributeError):
        # PyYAML's marked errors and scalar conversion errors can contain raw source values.
        raise ValueError(parse_error) from None
    from .launch_record import REPLAY_FIELD

    for item in (config, *patch_configs):
        if isinstance(item, dict) and REPLAY_FIELD in item:
            raise ValueError("私有启动快照请使用 perf-benchmark run 启动。")
        keys.extend(settings.get("apikey") for _, settings in inspector_settings(item))
    for item in (config, *patch_configs):
        _check_inspector_keys(item, keys)
    return root, config


def check_shared_inspector_keys(content):
    _load_shared_scenario(content, parse_error="无法读取场景 YAML，请检查语法和重复字段。")


def shareable_template(path):
    content = path.read_bytes()
    check_shared_inspector_keys(content)
    return content


class InvalidSweepTemplate(ValueError):
    """A template error with a fixed, user-facing message."""


@dataclass
class Template:
    base_dir: Path
    config: dict
    fields: dict
    # Each scalar alias writes the same value to another location in this fresh config.
    bindings: dict
    model_field: str | None = None
    dataset_policy: dict | None = None
    dataset_binding: dict | None = None
    group: str | None = None
    controls: dict | None = None


BUNDLED_TEMPLATES = Path(__file__).resolve().with_name("scenario_templates")


def catalog(directory=None):
    directory = Path(directory) if directory else BUNDLED_TEMPLATES
    entries = {}
    for path in sorted(directory.glob("*.yaml")):
        title, group = scenario_header(path)
        entries[f"preset:{path.stem}"] = (title, path, group)
    return entries


def _concurrency_bound(settings):
    sweep = settings.get("sweep", {})
    if sweep.get("axis") != "max_concurrency":
        return "max_concurrency", settings.get("max_concurrency")
    if "search" not in sweep:
        return "sweep/values", sweep.get("values")
    search = sweep["search"]
    if not isinstance(search, dict):
        raise ValueError("并发搜索配置必须是对象。")
    return "sweep/search/max", search.get("max")


def _dataset_policy(config):
    if "workbench" not in config:
        return None
    metadata = config.pop("workbench")
    if not isinstance(metadata, dict) or set(metadata) != {"dataset"}:
        raise ValueError("workbench 只接受 dataset 声明。")
    policy = metadata["dataset"]
    if not isinstance(policy, dict) or "generate_dataset" in config:
        raise ValueError("从目录选择数据集的场景不能同时生成数据。")
    if "fixed" in policy:
        source = policy.get("source")
        if (set(policy) - {"fixed", "source"} or not valid_id(policy["fixed"])
                or ("source" in policy and (not isinstance(source, str) or not source))):
            raise ValueError("请提供固定数据集 ID 和可选的读取范围。")
    else:
        accepts = policy.get("accepts")
        installed = create_registry().names("normalization")
        if (set(policy) - {"accepts", "normalization_defaults"} or not isinstance(accepts, list) or not accepts
                or not all(name in installed for name in accepts)):
            raise ValueError("workbench.dataset.accepts 需要列出兼容的 Normalization 插件。")
        defaults = policy.get("normalization_defaults", {})
        if not isinstance(defaults, dict) or any(
            name not in accepts or not isinstance(settings, dict) or settings.keys() - registration_fields(name).keys()
            for name, settings in defaults.items()
        ):
            raise ValueError("normalization_defaults 只能为兼容适配器声明数据集参数。")
    pipeline = config.get("pipeline", {})
    loader, normalization = (pipeline.get(stage) for stage in ("loader", "normalization"))
    if (not isinstance(loader, dict) or set(loader) - {"plugin", "settings"} or loader.get("plugin") != LOADER
            or not isinstance(loader.get("settings", {}), dict)
            or loader.get("settings", {}).keys() - LOADER_OPTIONS):
        raise ValueError("使用登记数据集的模板中，Loader 只配置 hf-datasets 的 batch_rows 和 cache_dir。")
    if (not isinstance(normalization, dict) or set(normalization) - {"settings"}
            or not isinstance(normalization.get("settings", {}), dict)):
        raise ValueError("登记数据集提供 Normalization 插件，模板可以补充 settings。")
    return policy


def read_template(path, *, adapter=None, options=None, strict=True):
    """The composer gives source marks for comments and identity for scalar aliases."""
    source = path.read_text(encoding="utf-8")
    may_be_form = any(marker in source for marker in ("<|", "\\", "$field", "generate_dataset", "workbench"))
    root, config = _load_shared_scenario(
        source, parse_error="无法读取场景模板。" if may_be_form else "cannot read config summary",
    )
    root, config, group, controls = resolve_method(root, config, adapter, options, strict=strict)
    if not may_be_form:
        return None
    fields, nodes, containers = {}, {}, set()
    lines = source.splitlines()

    def visit(node, value, pointer, parent, key):
        descriptor = value if isinstance(value, dict) and "$field" in value else None
        if descriptor is not None or isinstance(node, yaml.ScalarNode):
            if descriptor is None and node.tag != "tag:yaml.org,2002:str":
                return
            if node not in nodes:
                if descriptor is not None and (len(node.value) != len(descriptor) or any(
                    name.value == "options" and isinstance(child, yaml.MappingNode)
                    and len(child.value) != len(descriptor["options"]) for name, child in node.value
                )):
                    raise ValueError(f"字段 {pointer} 的表单声明中有重复的键。")
                mark = node.end_mark
                tail = lines[mark.line][mark.column:].lstrip() if mark.line < len(lines) else ""
                hint = tail[1:].strip() if tail.startswith("#") else ""
                marker = descriptor["$field"] if descriptor is not None else node.value
                field = template_field(marker, pointer, hint, descriptor)
                if field is None:
                    return
                fields[pointer] = field
                nodes[node] = (pointer, [])
            nodes[node][1].append((pointer, parent, key))
            return
        if node in containers:
            raise ValueError("表单模板只能复用标量锚点。")
        containers.add(node)
        if isinstance(node, yaml.MappingNode):
            seen = set()
            for name, child in node.value:
                if (name.tag != "tag:yaml.org,2002:str" or name.value in seen or RESERVED.search(name.value)):
                    raise ValueError("模板字段名必须是唯一的固定字符串。")
                seen.add(name.value)
                escaped = name.value.replace("~", "~0").replace("/", "~1")
                visit(child, value[name.value], f"{pointer}/{escaped}", value, name.value)
        else:
            for i, child in enumerate(node.value):
                visit(child, value[i], f"{pointer}/{i}", value, i)

    try:
        # A comment or an unrelated escaped string does not make an ordinary YAML a form.
        has_marker = any(isinstance(token, ScalarToken) and (token.value == "$field" or RESERVED.search(token.value))
                         for token in yaml.scan(source))
        if not has_marker and "generate_dataset" not in source and "workbench" not in source:
            return None
        if root is None:
            return None
        if not isinstance(config, dict):
            raise ValueError("场景 YAML 顶层必须是对象。")
        if not has_marker and not {"generate_dataset", "workbench"} & config.keys():
            return None
        visit(root, config, "", None, None)
    except (yaml.YAMLError, RecursionError, KeyError, IndexError, TypeError):
        raise ValueError("无法读取场景模板。") from None
    if not fields and not {"generate_dataset", "workbench"} & config.keys():
        return None
    bindings = dict(nodes.values())
    for key, places in bindings.items():
        field = fields[key]
        if (field["kind"] == "INT" and not field["required"]
                and any(pointer in SEED_FIELDS for pointer, _, _ in places)):
            field.setdefault("default", DEFAULT_SCENARIO_SEED)
    locations = {pointer: key for key, places in bindings.items() for pointer, _, _ in places}
    if "/name" in locations:
        raise ValueError("模板的场景名称必须固定。")
    if not isinstance(config.get("pipeline"), dict) or not isinstance(config["pipeline"].get("executor"), dict):
        raise ValueError("模板缺少有效的 pipeline.executor。")
    dataset_policy = _dataset_policy(config)
    executor_config = config["pipeline"]["executor"]
    executor = executor_config.get("settings", {})
    if not isinstance(executor, dict):
        raise ValueError("executor.settings 必须是对象。")
    if "api_key" in executor and (fields.get(API_KEY, {}).get("kind") != "STR"
                                  or len(bindings[API_KEY]) != 1 or "api_keys" in executor):
        raise ValueError("API Key 必须使用独立的 STR 占位符。")
    for prefix, settings in inspector_settings(config):
        for key in settings:
            pointer = prefix + key
            if pointer in fields:
                fields[pointer]["inspector"] = True
        pointer = prefix + "apikey"
        if ENV_REFERENCE.fullmatch(str(settings.get("apikey", ""))):
            continue
        if fields.get(pointer, {}).get("kind") != "STR" or len(bindings[pointer]) != 1:
            raise ValueError("Inspector API Key 必须使用独立的 STR 占位符或环境变量。")
        fields[pointer]["secret"] = True
    scheduler = config["pipeline"].get("scheduler", {})
    settings = scheduler.get("settings", {}) if isinstance(scheduler, dict) else {}
    sweep = settings.get("sweep", {}) if isinstance(settings, dict) else {}
    if not isinstance(scheduler, dict) or not isinstance(settings, dict) or not isinstance(sweep, dict):
        raise ValueError("scheduler、settings 和 sweep 必须是对象。")
    cap_key = locations.get(SCHEDULER + "max_active_sessions")
    cap = fields.get(cap_key)
    if isinstance(settings.get("max_active_sessions"), list) or (cap and cap["kind"].endswith("[]")):
        if (sweep.get("axis") != "max_concurrency" or "values" not in sweep
                or scheduler.get("plugin") not in {"session-open-loop", "session-closed-loop"}):
            raise InvalidSweepTemplate("活跃会话上限列表仅适用于多轮场景的显式并发档位。多轮请求速率扫描可填写单个活跃会话上限。")
        if cap and cap["kind"] == "INT[]" and len(bindings[cap_key]) == 1:
            cap["allowScalar"] = True
    if sweep.get("axis") in ("max_concurrency", "request_rate") and "values" in sweep:
        points_field = locations.get(SCHEDULER + "sweep/values")
        if points_field is not None:
            fields[points_field]["sweepAxis"] = sweep["axis"]
        for setting in ("stop/session_count", "max_active_sessions"):
            field_key = locations.get(SCHEDULER + setting)
            field = fields.get(field_key)
            if field and field_key != points_field and field["kind"] == "INT[]":
                field.update(sweepAxis=sweep["axis"], pairedWith=points_field or sweep["values"])
    if cap and scheduler.get("plugin") == "session-closed-loop":
        endpoint, bound = _concurrency_bound(settings)
        bound_field = locations.get(SCHEDULER + endpoint, bound)
        if cap_key != bound_field:
            cap["minimumFrom"] = bound_field
    model_field = None
    if executor_config.get("plugin") in _MODEL_CATALOG_PLUGINS:
        model_field = next((key for key, places in bindings.items() if fields[key]["kind"] == "STR"
                            and any(pointer == MODEL for pointer, _, _ in places)), None)
        if model_field is not None:
            connection_fields = {}
            for name, places in bindings.items():
                for pointer, _, _ in places:
                    if pointer == BASE_URL:
                        connection_fields["baseUrl"] = name
                    elif pointer == API_KEY:
                        connection_fields["apiKey"] = name
            fields[model_field].update(hint="搜索或手动填写模型名称", modelDiscovery=connection_fields)
    return Template(path.resolve().parent, config, fields, bindings, model_field, dataset_policy,
                    group=group, controls=controls)


def preview_fields(template):
    fields = {}
    for key, field in template.fields.items():
        if field["kind"] in {"TOKENS", "DURATION"}:
            field = {**field, "kind": "STR"}
        elif isinstance(field.get("default"), list):
            field = {**field, "default": ", ".join(map(str, field["default"]))}
        fields[key] = field
    loader = template.config["pipeline"].get("loader", {})
    settings = loader.get("settings", {}) if isinstance(loader, dict) else {}
    if not isinstance(settings, dict):
        settings = {}
    root = WORK / "datasets"
    for key, places in template.bindings.items():
        if template.fields[key]["kind"] != "STR":
            continue
        pointers = {pointer for pointer, _, _ in places}
        if DATASET in pointers:
            builder = settings.get("dataset")
            suffixes = local_file_suffixes(builder) if isinstance(builder, str) else frozenset()
            recursive = settings.get("recursive") is True
            directory_mode = "递归读取目录及下级目录" if recursive else "仅读取所选目录的当前层"
            fields[key] = {**fields[key], "picker": "dataset",
                           "choices": workbench_datasets.file_choices(root, suffixes, recursive=recursive) if suffixes else [],
                           "hint": f"{fields[key]['hint']} 目录 {root}。此场景{directory_mode}。可在设置中上传。".strip()}
        elif SAVED_DATASET in pointers and settings.get("data_files") is None and loader.get("plugin") == "hf-datasets":
            split = settings.get("split")
            split = split if isinstance(split, str) and split not in MARKERS else None
            fields[key] = {**fields[key], "picker": "dataset",
                           "choices": workbench_datasets.saved_choices(root, split),
                           "hint": f"目录 {root}。支持 Hugging Face 保存的数据集目录，按场景的 split 读取。也可手动填写本地路径或 Hub ID。"}
    selectable = {
        key for key, places in template.bindings.items()
        if template.fields[key]["kind"] == "STR" and any(pointer in TOKENIZER_FIELDS for pointer, _, _ in places)
    }
    if not selectable:
        return fields
    root = WORK / "tokenizer"
    choices = [{"value": name, "label": name} for name in workbench_assets.tokenizer_names(root)]
    hint = f"目录 {root}。可在设置中上传 Tokenizer。"
    return fields | {
        key: {**template.fields[key], "choices": choices,
              "hint": hint if template.fields[key]["required"] else "数据已含所需 token 数时可留空。" + hint}
        for key in selectable
    }


def _mounted_path(value, root, *, directory=False):
    label = "Tokenizer" if directory else "数据集"
    try:
        path = (root / value).resolve()
        root_path = root.resolve()
        usable = path.is_relative_to(root_path) and (path.is_dir() or (not directory and path.is_file()))
        if usable and not directory and path.is_dir():
            usable = all(not child.is_symlink() or child.resolve().is_relative_to(root_path) for child in path.iterdir())
    except (OSError, RuntimeError, ValueError):
        usable = False
    if not usable:
        raise ValueError(f"请确认{label}已挂载到 {root} 并填写有效路径。")
    return str(path)


def _monitor_targets(endpoints, service):
    targets = []
    for line in endpoints:
        endpoint = line.strip()
        if not endpoint:
            continue
        try:
            url = urlsplit(endpoint)
            host = url.hostname
            if (url.scheme not in ("http", "https") or not host or url.username is not None
                    or re.search(r"[?#\\\s\x00-\x1f\x7f]", endpoint) or contains_secret(endpoint)
                    or url.port == 0 or url.netloc.endswith(":")):
                raise ValueError
            port = url.port or (443 if url.scheme == "https" else 80)
        except ValueError:
            raise ValueError("监控地址需要独立的 HTTP(S) URL，不可包含凭据、查询参数或片段。") from None
        address = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
        targets.append({"address": address, "scheme": url.scheme, "metrics_path": url.path or "/metrics",
                        "service_name": service})
    return targets


def _validate(name, kind, value):
    if kind == "TOKENS":
        value, kind = token_count(value), "INT"
    if kind == "DURATION":
        value, kind = duration_seconds(value), "FLOAT"
    valid = {
        "STR": lambda: isinstance(value, str) and value.strip() and "\x00" not in value,
        "INT": lambda: type(value) is int and abs(value) < 2**53,
        "FLOAT": lambda: type(value) in (int, float) and math.isfinite(value),
        "BOOL": lambda: type(value) is bool,
        "STR[]": lambda: isinstance(value, list) and value and all(
            isinstance(item, str) and item.strip() and "\x00" not in item and not RESERVED.search(item)
            for item in value),
        "INT[]": lambda: isinstance(value, list) and value and all(type(item) is int and abs(item) < 2**53 for item in value),
        "FLOAT[]": lambda: isinstance(value, list) and value and all(
            type(item) in (int, float) and math.isfinite(item) for item in value),
    }
    if not valid[kind]():
        raise ValueError(f"请填写有效的 {kind} 参数：{name}。")
    if name in MONITOR_SERVICES:
        if kind not in ("STR", "STR[]"):
            raise ValueError("监控地址需要 STR 或 STR[] 占位符。")
        if kind == "STR[]" and any("," in item or "，" in item for item in value):
            raise ValueError("监控地址列表的每一项只能填写一个 URL。")
        endpoints = value.splitlines() if kind == "STR" else value
        return _monitor_targets(endpoints, MONITOR_SERVICES[name])
    if (name in TOKENIZER_FIELDS or name in (DATASET, EXECUTOR + "base_url", MODEL)) and kind != "STR":
        raise ValueError(f"字段 {name} 需要 STR 占位符。")
    if name == EXECUTOR + "base_url":
        try:
            url = urlsplit(value)
            valid_url = (url.scheme in ("http", "https") and url.hostname and url.username is None
                         and not url.query and not url.fragment and not any(char.isspace() for char in value))
            _ = url.port
        except ValueError:
            valid_url = False
        if not valid_url or contains_secret(value):
            raise ValueError("请填写有效的 HTTP 或 HTTPS 服务地址。")
    if name == MODEL and contains_secret(value):
        raise ValueError("请在 API Key 字段中填写凭据。")
    if name in TOKENIZER_FIELDS:
        return _mounted_path(value, WORK / "tokenizer", directory=True)
    if name == DATASET:
        return _mounted_path(value, WORK / "datasets")
    if name == "/application/conditions/gpu_count" and (type(value) is not int or value < 1):
        raise ValueError("GPU 数量必须是正整数。")
    return float(value) if kind == "FLOAT" else value


def _bind_parameters(template, inputs, *, partial=False):
    fields, bindings = template.fields, template.bindings
    if inputs is None:
        inputs = {}
    if not isinstance(inputs, dict) or inputs.keys() - fields.keys():
        raise ValueError("场景参数不适用，请重新选择场景。")
    environment = {}
    omitted_items = {}
    for name, targets in bindings.items():
        if partial and name not in inputs:
            continue
        field = fields[name]
        raw = inputs.get(name)
        if raw is None or (isinstance(raw, str) and not raw.strip()) or (field["kind"] == "STR[]" and raw == []):
            if field["required"]:
                if any(pointer in TOKENIZER_FIELDS for pointer, _, _ in targets):
                    raise ValueError(f"请选择 Tokenizer。可将与模型匹配的文件放入 {WORK / 'tokenizer'} 后刷新页面。")
                raise ValueError(f"请填写必填参数 {name}。")
            raw = field.get("default")
            if raw is None:
                for _, parent, key in targets:
                    if isinstance(parent, list):
                        omitted_items.setdefault(id(parent), (parent, []))[1].append(key)
                    else:
                        del parent[key]
                continue
        if isinstance(raw, str) and RESERVED.search(raw):
            raise ValueError(f"请将 {name} 中的占位符替换为实际值。")
        for pointer, parent, key in targets:
            try:
                kind = "INT" if field.get("allowScalar") and type(raw) is int else field["kind"]
                value = _validate(pointer, kind, raw)
            except OverflowError:
                raise ValueError(f"数值超出范围：{name}。") from None
            if field.get("secret"):
                if "\r" in value or "\n" in value:
                    raise ValueError("请填写单行 Inspector API Key。")
                if ENV_REFERENCE.fullmatch(value):
                    parent[key] = value
                else:
                    environment[INSPECTOR_KEY_ENV] = value
                    parent[key] = "${" + INSPECTOR_KEY_ENV + "}"
            elif pointer == API_KEY:
                del parent[key]
                if "\r" in value or "\n" in value:
                    raise ValueError("请填写单行 API Key。")
                environment[KEY_ENV] = value
            else:
                parent[key] = value
    for items, indices in omitted_items.values():
        for index in sorted(indices, reverse=True):
            del items[index]
    keys = (settings.get("apikey") for _, settings in inspector_settings(template.config))
    _check_inspector_keys(template.config, keys)
    return environment


async def _model_ids(settings, environment):
    base = _validate(BASE_URL, "STR", settings.get("base_url")).rstrip("/")
    verify_ssl = settings.get("verify_ssl", False)
    if type(verify_ssl) is not bool:
        raise ValueError("请检查服务的 TLS 验证设置。")
    headers = dict(validate_extra_headers(settings.get("extra_headers", {})))
    auth = {**settings}
    if KEY_ENV in environment:
        auth["api_keys"] = [{"env": KEY_ENV}]
    validate_api_keys(auth)
    entry = next((key for key in auth["api_keys"] if key.get("weight", 1) > 0), None)
    if entry is not None:
        key = environment.get(entry["env"], os.environ.get(entry["env"]))
        if not key or not key.strip() or "\r" in key or "\n" in key:
            raise ValueError("无法获取模型，请检查场景配置的 API Key。")
        headers["Authorization"] = f"Bearer {key}"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as client:
            async with client.get(base + "/v1/models", headers=headers, allow_redirects=False,
                                  ssl=verify_ssl) as response:
                if response.status != 200:
                    raise ValueError(f"无法从 /v1/models 获取模型（HTTP {response.status}）。请检查服务地址和 API Key，或手动填写模型名称。")
                try:
                    await response.content.readexactly(1024 * 1024 + 1)
                except asyncio.IncompleteReadError as exc:
                    body = exc.partial
                else:
                    raise ValueError("/v1/models 响应超过大小限制，请手动填写模型名称。")
    except (aiohttp.ClientError, TimeoutError, UnicodeError):
        raise ValueError("无法连接 /v1/models，请检查服务地址，或手动填写模型名称。") from None
    try:
        payload = orjson.loads(body)
    except orjson.JSONDecodeError:
        payload = None
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise ValueError("/v1/models 响应格式无效，请手动填写模型名称。")
    models = set()
    for row in rows:
        model = row.get("id") if isinstance(row, dict) else None
        if (isinstance(model, str) and model.isprintable() and model == model.strip()
                and not contains_secret(model) and not RESERVED.search(model)):
            models.add(model)
    return sorted(models)


async def preview_models(template, inputs):
    if template is None or template.model_field is None:
        raise ValueError("该场景不支持模型发现。")
    allowed = set(template.fields[template.model_field]["modelDiscovery"].values())
    if not isinstance(inputs, dict) or inputs.keys() - allowed:
        raise ValueError("模型发现仅接收当前场景的连接参数。")
    environment = await asyncio.to_thread(_bind_parameters, template, inputs, partial=True)
    settings = template.config["pipeline"]["executor"]["settings"]
    return await _model_ids(settings, environment)


async def launch_yaml(template, inputs, *, catalog=None, selection=None):
    environment = await asyncio.to_thread(_bind_parameters, template, inputs)
    if template.dataset_policy is not None:
        if catalog is None:
            raise ValueError("该模板需要工作台的数据集登记目录。")
        template.dataset_binding = await asyncio.to_thread(catalog.bind, template, selection)
    elif selection is not None:
        raise ValueError("该场景已自行配置数据来源。")
    if template.model_field is not None:
        settings = template.config["pipeline"]["executor"]["settings"]
        if "model" not in settings:
            models = await _model_ids(settings, environment)
            if not models:
                raise ValueError("/v1/models 没有返回可用模型，请检查模型服务或手动填写模型名称。")
            if len(models) > 1:
                raise ValueError("/v1/models 返回了多个模型，请选择或手动填写本次压测要使用的模型名称。")
            for pointer, parent, key in template.bindings[template.model_field]:
                parent[key] = _validate(pointer, "STR", models[0])
    return await asyncio.to_thread(_render_launch_yaml, template, environment), environment


def _render_launch_yaml(template, environment):
    config = template.config
    scheduler = config["pipeline"].get("scheduler", {})
    settings = scheduler.get("settings", {})
    if scheduler.get("plugin") == "session-closed-loop":
        cap = settings.get("max_active_sessions")
        _, bound = _concurrency_bound(settings)
        points = bound if isinstance(bound, list) else [bound]
        if points and all(type(n) is int for n in points):
            if type(cap) is int and max(points) > cap:
                raise ValueError(f"活跃会话上限至少应为 {max(points)}。")
            if isinstance(cap, list) and len(cap) == len(points):
                for index, (limit, concurrency) in enumerate(zip(cap, points), 1):
                    if type(limit) is int and limit < concurrency:
                        raise ValueError(f"第 {index} 档活跃会话上限至少应为 {concurrency}。")
    try:
        pipeline = config["pipeline"]
        # Map the Docker mount names to their equivalents on a native workbench.
        for stage, key, subpath in (("loader", "cache_dir", "cache/datasets"),
                                    ("normalization", "tokenizer_path", "tokenizer")):
            settings = pipeline[stage].get("settings", {})
            if settings.get(key) == f"/work/{subpath}":
                settings[key] = str(WORK / subpath)
        body_store = pipeline["saver"].get("settings", {}).get("body_store", {})
        if body_store.get("path") == "/work/results/response-bodies":
            body_store["path"] = str(WORK / "results/response-bodies")
        obs = config.get("observation", {})
        if obs.get("discovery_dir") == "/work/targets":
            obs["discovery_dir"] = str(WORK / "targets")
            for key, env in (("host", "PERF_WORKBENCH_OBSERVER_BIND"),
                             ("advertise_host", "PERF_WORKBENCH_OBSERVER_HOST"),
                             ("otlp_endpoint", "PERF_WORKBENCH_OTLP_ENDPOINT")):
                if env in os.environ:
                    obs[key] = os.environ[env]
        if obs.get("enabled") is True:
            if trace_mode := os.environ.get("PERF_WORKBENCH_TRACE_MODE"):
                obs.setdefault("trace_mode", trace_mode)
            if sample_rate := os.environ.get("PERF_WORKBENCH_TRACE_SAMPLE_RATE"):
                obs["sample_rate"] = float(sample_rate)
        scheduler = pipeline["scheduler"].get("settings", {})
        sweep = scheduler.get("sweep", {})
        registry = create_registry()
        stages = registry.bind_pipeline(pipeline)
        stages["scheduler"].plugin.validate_metrics(stages["metrics"].plugin)
        random_seed(config.get("seed", 0))
        ObservationSettings.parse(obs, base_dir=template.base_dir)
        if KEY_ENV in environment:
            # The key exists only in the child's environment. The parent validates its configuration.
            executor = pipeline["executor"]
            executor["settings"]["api_keys"] = [{"env": KEY_ENV}]
            registry.resolve("executor", executor["plugin"]).settings_parser(executor["settings"])
    except (TypeError, KeyError, AttributeError, OverflowError, PluginNotFound):
        raise ValueError("场景参数类型或配置结构无效。") from None
    except ValueError:
        # Plugin validation messages may quote arbitrary config values.
        raise ValueError("场景参数无效，请检查扫描档位、每档会话数、搜索范围及插件设置。") from None
    application = config.get("application", {})
    if not isinstance(application, dict):
        raise ValueError("application 必须是对象。")
    generated = "generate_dataset" in config
    if generated:
        from .workbench_prefix import validate_generation
        validate_generation(config, WORK / "tokenizer")
    if "preparation" in application:
        from .preparation import ServicePreparation
        try:
            preparation = ServicePreparation(application["preparation"], pipeline["executor"],
                                             base_dir=template.base_dir, seed=config.get("seed", 0))
        except (TypeError, ValueError, KeyError, AttributeError):
            raise ValueError("服务预热参数无效，请检查预热条数、并发数和缓存隔离设置。") from None
        warmup = preparation.cache_settings
        if warmup and warmup.minimum_requests > warmup.request_limit:
            raise ValueError(f"所选预热参数至少需要 {warmup.minimum_requests} 次请求，超过预热总请求上限 {warmup.request_limit}。")
        if warmup and warmup.source != "dataset" and warmup.sessions is not None:
            parsed = stages["scheduler"].settings
            counts = parsed.get("sweep", {}).get("session_counts") or [parsed.get("stop", {}).get("session_count")]
            if any(count is not None and count < warmup.sessions for count in counts):
                raise ValueError("预热会话数不能超过任何一档正式运行的会话数。")
    if "search" in sweep and sweep["axis"] == "max_concurrency" and "session_count" in scheduler.get("stop", {}):
        minimum = sweep["slo"].get("min_samples", 1) + max(sweep["search"]["max"], scheduler.get("max_active_sessions", 0))
        if scheduler["stop"]["session_count"] < minimum:
            raise ValueError(f"当前搜索范围每档至少需要 {minimum} 个会话，请调整范围或模板的会话数。")
    loader = stages["loader"]
    if not generated and loader.name == "hf-datasets":
        try:
            validate_local_inputs(loader.settings, template.base_dir)
        except (OSError, ValueError):
            raise ValueError("请检查数据集路径、文件格式和内容；需要至少一个有效的非空数据文件。") from None
    tokenizer = stages["normalization"].plugin.tokenizer_path
    if tokenizer:
        try:
            ModelTokenizer(tokenizer, base_dir=template.base_dir)
        except Exception:
            default_dir = WORK / "tokenizer"
            directory = str(default_dir) if tokenizer == str(default_dir) else "场景配置的 tokenizer_path 目录"
            raise ValueError(
                f"缺少可用的 Tokenizer。请将与模型匹配的完整 tokenizer 文件放入 {directory} 后重试。"
            ) from None
    rendered = yaml.safe_dump(config, allow_unicode=True)
    if RESERVED.search(rendered):
        raise ValueError("启动配置仍包含未填写的占位符。")
    if template.dataset_binding is not None:
        template.dataset_binding["loader"] = {"plugin": LOADER, "settings": {
            key: value for key, value in pipeline["loader"]["settings"].items() if not contains_secret(value)
        }}
    return rendered
