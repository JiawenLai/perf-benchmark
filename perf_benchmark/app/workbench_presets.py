"""Discover editable scalar nodes in workbench YAMLs and bind typed form values."""
from dataclasses import dataclass
import math
import os
import re
from pathlib import Path
from urllib.parse import urlsplit
from yaml.tokens import ScalarToken

import yaml

from .redaction import contains_secret
from perf_benchmark.core.errors import PluginNotFound
from perf_benchmark.plugins import create_registry
from perf_benchmark.core.observation import ObservationSettings
from perf_benchmark.core.validation import random_seed
from perf_benchmark.plugins.loader.hf_datasets import validate_local_inputs

WORK = Path(os.environ.get("PERF_WORKBENCH_WORK_ROOT", "/work")).resolve()
MARKERS = {f"<| {kind}{suffix} |>": (kind, suffix == "")
           for kind in ("STR", "INT", "FLOAT", "BOOL", "INT[]", "STR[]") for suffix in ("", "?")}
RESERVED = re.compile(r"<\|(?:\s*(?:PAD|(?:STR|INT)(?:\[\])?|FLOAT|BOOL)\??\s*|\s+[A-Za-z_][A-Za-z0-9_]*(?:\[\])?\??\s+)\|>")
EXECUTOR = "/pipeline/executor/settings/"
API_KEY = EXECUTOR + "api_key"
DATASET = "/pipeline/loader/settings/data_files"
TOKENIZER = "/pipeline/normalization/settings/tokenizer_path"
KEY_ENV = "PERF_WORKBENCH_RUN_API_KEY"
SCHEDULER = "/pipeline/scheduler/settings/"
MONITOR_SERVICES = {"/observation/targets/engines": "inference", "/observation/targets/gpu": "gpu-exporter"}


@dataclass
class Template:
    base_dir: Path
    config: dict
    fields: dict
    # Each scalar alias writes the same value to another location in this fresh config.
    bindings: dict


BUNDLED_TEMPLATES = Path(__file__).resolve().with_name("scenario_templates")


def catalog(directory=None):
    directory = Path(directory) if directory else BUNDLED_TEMPLATES
    entries = {}
    for path in sorted(directory.glob("*.yaml")):
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
        entries[f"preset:{path.stem}"] = (config["name"], path)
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


def read_template(path):
    """The composer gives source marks for comments and identity for scalar aliases."""
    source = path.read_text(encoding="utf-8")
    if "<|" not in source and "\\" not in source and "generate_dataset" not in source:
        return None
    fields, nodes, containers = {}, {}, set()
    lines = source.splitlines()

    def visit(node, value, pointer, parent, key):
        if isinstance(node, yaml.ScalarNode):
            if node.tag != "tag:yaml.org,2002:str":
                return
            declaration = MARKERS.get(node.value)
            if declaration is None:
                if RESERVED.search(node.value):
                    raise ValueError(f"字段 {pointer} 含无效占位符；占位符必须独占字段值。")
                return
            kind, required = declaration
            if node not in nodes:
                mark = node.end_mark
                tail = lines[mark.line][mark.column:].lstrip()
                hint = tail[1:].strip() if tail.startswith("#") else ""
                fields[pointer] = {"kind": kind, "required": required, "hint": hint}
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

    loader = yaml.SafeLoader(source)
    try:
        # A comment or an unrelated escaped string does not make an ordinary YAML a form.
        has_marker = any(isinstance(token, ScalarToken) and RESERVED.search(token.value) for token in yaml.scan(source))
        if not has_marker and "generate_dataset" not in source:
            return None
        root = loader.get_single_node()
        if root is None:
            return None
        config = loader.construct_document(root)
        if not isinstance(config, dict):
            raise ValueError("场景 YAML 顶层必须是对象。")
        if not has_marker and "generate_dataset" not in config:
            return None
        visit(root, config, "", None, None)
    except (yaml.YAMLError, RecursionError, KeyError, IndexError, TypeError):
        raise ValueError("无法读取场景模板。") from None
    finally:
        loader.dispose()
    if not fields and "generate_dataset" not in config:
        return None
    bindings = dict(nodes.values())
    if isinstance(config.get("name"), str) and config["name"] in MARKERS:
        raise ValueError("模板的场景名称必须固定。")
    if not isinstance(config.get("pipeline"), dict) or not isinstance(config["pipeline"].get("executor"), dict):
        raise ValueError("模板缺少有效的 pipeline.executor。")
    executor = config["pipeline"]["executor"].get("settings", {})
    if not isinstance(executor, dict):
        raise ValueError("executor.settings 必须是对象。")
    if "api_key" in executor and (fields.get(API_KEY, {}).get("kind") != "STR"
                                  or len(bindings[API_KEY]) != 1 or "api_keys" in executor):
        raise ValueError("API Key 必须使用独立的 STR 占位符。")
    scheduler = config["pipeline"].get("scheduler", {})
    settings = scheduler.get("settings", {}) if isinstance(scheduler, dict) else {}
    sweep = settings.get("sweep", {}) if isinstance(settings, dict) else {}
    if not isinstance(scheduler, dict) or not isinstance(settings, dict) or not isinstance(sweep, dict):
        raise ValueError("scheduler、settings 和 sweep 必须是对象。")
    count = fields.get(SCHEDULER + "stop/session_count")
    if count and count["kind"] == "INT[]" and sweep.get("axis") == "max_concurrency":
        points = sweep.get("values")
        if isinstance(points, list) and all(type(n) is int for n in points):
            count["concurrency"] = points
        else:
            for key, places in bindings.items():
                if any(p == SCHEDULER + "sweep/values" for p, _, _ in places):
                    count["concurrency"] = key
                    break
    cap = fields.get(SCHEDULER + "max_active_sessions")
    if cap and scheduler.get("plugin") == "session-closed-loop":
        endpoint, bound = _concurrency_bound(settings)
        cap["minimumFrom"] = next((key for key, places in bindings.items()
                                   if any(p == SCHEDULER + endpoint for p, _, _ in places)), bound)
    return Template(path.resolve().parent, config, fields, bindings)


def _mounted_path(value, root, *, directory=False):
    label = "Tokenizer" if directory else "数据集"
    try:
        path = (root / value).resolve()
        usable = path.is_relative_to(root.resolve()) and (path.is_dir() or (not directory and path.is_file()))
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
    valid = {
        "STR": lambda: isinstance(value, str) and value.strip() and "\x00" not in value,
        "INT": lambda: type(value) is int and abs(value) < 2**53,
        "FLOAT": lambda: type(value) in (int, float) and math.isfinite(value),
        "BOOL": lambda: type(value) is bool,
        "STR[]": lambda: isinstance(value, list) and value and all(
            isinstance(item, str) and item.strip() and "\x00" not in item and not RESERVED.search(item)
            for item in value),
        "INT[]": lambda: isinstance(value, list) and value and all(type(item) is int and abs(item) < 2**53 for item in value),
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
    if name in (DATASET, TOKENIZER, EXECUTOR + "base_url", EXECUTOR + "model") and kind != "STR":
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
    if name == EXECUTOR + "model" and contains_secret(value):
        raise ValueError("请在 API Key 字段中填写凭据。")
    if name in (DATASET, TOKENIZER):
        return _mounted_path(value, WORK / ("tokenizer" if name == TOKENIZER else "data"), directory=name == TOKENIZER)
    if name == "/application/conditions/gpu_count" and (type(value) is not int or value < 1):
        raise ValueError("GPU 数量必须是正整数。")
    return float(value) if kind == "FLOAT" else value


def launch_yaml(template, inputs):
    config, fields, bindings = template.config, template.fields, template.bindings
    if inputs is None:
        inputs = {}
    if not isinstance(inputs, dict) or inputs.keys() - fields.keys():
        raise ValueError("场景参数不适用，请重新选择场景。")
    environment = {}
    omitted_items = {}
    for name, targets in bindings.items():
        raw = inputs.get(name)
        if raw is None or (isinstance(raw, str) and not raw.strip()) or (fields[name]["kind"] == "STR[]" and raw == []):
            if fields[name]["required"]:
                raise ValueError(f"请填写必填参数 {name}。")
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
                value = _validate(pointer, fields[name]["kind"], raw)
            except OverflowError:
                raise ValueError(f"数值超出范围：{name}。") from None
            if pointer == API_KEY:
                del parent[key]
                if "\r" in value or "\n" in value:
                    raise ValueError("请填写单行 API Key。")
                environment[KEY_ENV] = value
            else:
                parent[key] = value
    for items, indices in omitted_items.values():
        for index in sorted(indices, reverse=True):
            del items[index]
    scheduler = config["pipeline"].get("scheduler", {})
    settings = scheduler.get("settings", {})
    if scheduler.get("plugin") == "session-closed-loop" and type(settings.get("max_active_sessions")) is int:
        _, bound = _concurrency_bound(settings)
        points = bound if isinstance(bound, list) else [bound]
        if points and all(type(n) is int for n in points) and max(points) > settings["max_active_sessions"]:
            raise ValueError(f"活跃会话上限至少应为 {max(points)}。")
    try:
        pipeline = config["pipeline"]
        # Map the Docker mount names to their equivalents on a native workbench.
        for stage, key, subpath in (("loader", "cache_dir", "cache/datasets"),
                                    ("normalization", "tokenizer_path", "tokenizer")):
            settings = pipeline[stage].get("settings", {})
            if settings.get(key) == f"/work/{subpath}":
                settings[key] = str(WORK / subpath)
        obs = config.get("observation", {})
        if obs.get("discovery_dir") == "/work/targets":
            obs["discovery_dir"] = str(WORK / "targets")
            for key, env in (("advertise_host", "PERF_WORKBENCH_OBSERVER_HOST"),
                             ("otlp_endpoint", "PERF_WORKBENCH_OTLP_ENDPOINT")):
                if env in os.environ:
                    obs[key] = os.environ[env]
        scheduler = pipeline["scheduler"].get("settings", {})
        sweep = scheduler.get("sweep", {})
        registry = create_registry()
        stages = registry.bind_pipeline(pipeline)
        stages["scheduler"].plugin.validate_metrics(stages["metrics"].plugin)
        random_seed(config.get("seed", 0))
        ObservationSettings.parse(obs, base_dir=template.base_dir)
        if environment:
            # The key exists only in the child's environment. The parent validates its configuration.
            executor = pipeline["executor"]
            executor["settings"]["api_keys"] = [{"env": KEY_ENV}]
            registry.resolve("executor", executor["plugin"]).settings_parser(executor["settings"])
    except (TypeError, KeyError, AttributeError, OverflowError, PluginNotFound):
        raise ValueError("场景参数类型或配置结构无效。") from None
    except ValueError:
        # Plugin validation messages may quote arbitrary config values.
        raise ValueError("场景参数无效，请检查并发档位、搜索范围及插件设置。") from None
    if "search" in sweep and sweep["axis"] == "max_concurrency" and "session_count" in scheduler.get("stop", {}):
        minimum = sweep["slo"].get("min_samples", 1) + max(sweep["search"]["max"], scheduler.get("max_active_sessions", 0))
        if scheduler["stop"]["session_count"] < minimum:
            raise ValueError(f"当前搜索范围每档至少需要 {minimum} 个会话，请调整范围或模板的会话数。")
    loader = stages["loader"]
    if "generate_dataset" in config:
        from .workbench_prefix import validate_generation
        validate_generation(config, WORK / "tokenizer")
    elif loader.name == "hf-datasets":
        try:
            validate_local_inputs(loader.settings, template.base_dir)
        except (OSError, ValueError):
            raise ValueError("请检查数据集路径、文件格式和内容；需要至少一个有效的非空数据文件。") from None
    tokenizer = pipeline["normalization"].get("settings", {}).get("tokenizer_path")
    if tokenizer and not (template.base_dir / Path(tokenizer).expanduser()).is_dir():
        raise ValueError("请检查 tokenizer 目录及挂载。")
    rendered = yaml.safe_dump(config, allow_unicode=True)
    if RESERVED.search(rendered):
        raise ValueError("启动配置仍包含未填写的占位符。")
    return rendered, environment
