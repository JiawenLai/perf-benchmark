"""Persist dataset bindings and resolve their sources on this deployment."""

import hashlib
import math
import os
import re
import tempfile
from pathlib import Path
from uuid import uuid4

from aiohttp import web
import orjson

from perf_benchmark.plugins import create_registry
from perf_benchmark.plugins.loader.hf_datasets import local_file_suffixes, parse_settings, resolve_local_files

from .redaction import contains_secret
from .workbench_assets import relative_path
from .workbench_dataset_fields import registration_fields, validate_registration_settings


LOADER = "hf-datasets"
LOADER_OPTIONS = {"batch_rows", "cache_dir"}
NORMALIZATION_OPTIONS = {"tokenizer_path", "multi_turn", "live_continuation"}
_SOURCE_KEYS = {"dataset", "split", "data_files", "recursive", "load_kwargs"}
_ID = re.compile(r"[a-f0-9]{32}")
_SOURCE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}")
_SECRET_KEY = re.compile(r"(?:password|secret|credential|token|api[-_]?keys?|authorization|headers?)", re.I)


def valid_id(value):
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _object(value, allowed, label):
    if not isinstance(value, dict) or value.keys() - allowed:
        raise ValueError(f"{label} 包含无效字段。")


def _safe_settings(value):
    if isinstance(value, dict):
        return all(isinstance(key, str) and not _SECRET_KEY.fullmatch(key) and _safe_settings(item)
                   for key, item in value.items())
    if isinstance(value, list):
        return all(_safe_settings(item) for item in value)
    if type(value) is int:
        return -(2**63) <= value < 2**63
    if type(value) is float:
        return math.isfinite(value)
    return value is None or type(value) in {str, bool}


def _local_path(root, value):
    path = root
    if value != ".":
        for part in relative_path(value).parts:
            path = path / part
            if path.is_symlink():
                raise ValueError("数据集路径不能包含符号链接。")
    if not path.exists():
        raise ValueError("数据集路径不存在，请检查文件或目录。")
    return path


def _saved_split(directory, split, *, check):
    """Resolve only the requested entry before asking HF to open it."""
    if (directory / "dataset_dict.json").exists():
        manifest = orjson.loads(_local_path(directory, "dataset_dict.json").read_bytes())
        splits = manifest.get("splits") if isinstance(manifest, dict) else None
        if not isinstance(splits, list) or split not in splits:
            raise ValueError("Hugging Face 已保存数据集没有这个 split。")
        if len(relative_path(split).parts) != 1:
            raise ValueError("Hugging Face split 名称无效。")
        directory = _local_path(directory, split)
    if not check:
        return directory
    try:
        state = orjson.loads(_local_path(directory, "state.json").read_bytes())
        shards = state["_data_files"]
        if not isinstance(shards, list) or not shards:
            raise ValueError("Hugging Face 已保存数据集没有 Arrow 分片。")
        for shard in shards:
            if not _local_path(directory, shard["filename"]).is_file():
                raise ValueError("Hugging Face 已保存数据集的 Arrow 分片无效。")
        if not _local_path(directory, "dataset_info.json").is_file():
            raise ValueError("Hugging Face 已保存数据集缺少 dataset_info.json。")
    except (KeyError, TypeError, orjson.JSONDecodeError):
        raise ValueError("Hugging Face 已保存数据集的元数据无效。") from None
    return directory


def _load_options(builder, options):
    allowed = {
        "json": {"field", "encoding"}, "csv": {"delimiter", "encoding", "column_names"},
        "text": {"encoding"},
    }.get(builder, set())
    _object(options, allowed, "Loader 的 load_kwargs")
    for key, value in options.items():
        if key == "delimiter":
            if isinstance(value, str) and len(value) == 1 and (value == "\t" or value.isprintable()):
                continue
            raise ValueError("delimiter 需要填写一个字符。")
        if key == "column_names":
            if isinstance(value, list) and value and all(isinstance(name, str) and name for name in value):
                continue
            raise ValueError("column_names 需要非空的列名列表。")
        if not isinstance(value, str) or not value or not value.isprintable():
            raise ValueError(f"Loader 的 {key} 需要填写有效文本。")


def _loader_settings(source, entry, *, check):
    _object(source, _SOURCE_KEYS, "读取范围")
    builder, split = source.get("dataset"), source.get("split")
    if not all(isinstance(value, str) and value and value.isprintable() for value in (builder, split)):
        raise ValueError("请填写数据来源和 Loader split。")
    params = source.copy()
    _load_options(builder, params.get("load_kwargs", {}))
    if suffixes := local_file_suffixes(builder):
        value = source.get("data_files")
        paths = value if isinstance(value, list) else [value]
        if not paths or any(not isinstance(path, str) for path in paths):
            raise ValueError("请填写要读取的文件或目录。")
        if len(set(paths)) != len(paths):
            raise ValueError("读取路径不能重复。")
        resolved = [str(_local_path(entry, path)) for path in paths]
        params["data_files"] = resolved if isinstance(value, list) else resolved[0]
        if check:
            files = resolve_local_files(resolved, base_dir=entry.parent, suffixes=suffixes,
                                        recursive=source.get("recursive") is True)
            if any(path.is_symlink() or not path.resolve().is_relative_to(entry) for path in files):
                raise ValueError("数据文件必须位于该资源目录内，且不能是符号链接。")
            if len(set(files)) != len(files):
                raise ValueError("读取路径有重叠，部分文件会被重复读取。")
            if not any(path.stat().st_size for path in files):
                raise ValueError("读取范围至少需要一个非空数据文件。")
    else:
        if "data_files" in source or "recursive" in source:
            raise ValueError("Hugging Face 已保存数据集通过目录和 split 读取。")
        local = _local_path(entry, builder)
        params["dataset"] = str(_saved_split(local, split, check=check))
    try:
        parse_settings(params)
    except (TypeError, ValueError):
        raise ValueError("读取范围的 hf-datasets 参数无效。") from None
    return params


class DatasetCatalog:
    def __init__(self, config_root: Path, data_root: Path):
        self.directory = config_root / ".dataset-bindings"
        self.data_root = data_root

    def items(self):
        if self.directory.is_symlink():
            raise ValueError("数据集登记目录无效。")
        records = [orjson.loads(path.read_bytes()) for path in self.directory.glob("*.json")
                   if valid_id(path.stem) and not path.is_symlink()]
        return sorted(records, key=lambda record: (record["display_name"].casefold(), record["id"]))

    def listing(self):
        local = [item for item in self.items() if isinstance(item["asset"], str)]
        names = create_registry().names("normalization")
        return {"root": str(self.data_root), "items": local,
                "normalizations": names, "normalization_fields": {name: registration_fields(name) for name in names}}

    def _entry(self, asset):
        if not isinstance(asset, str) or not asset:
            raise ValueError("请选择要登记的本地数据集资源。")
        if self.data_root.is_symlink() or len(relative_path(asset).parts) != 1:
            raise ValueError("数据集资源必须位于当前部署的数据集目录下。")
        return _local_path(self.data_root, asset)

    def save(self, request):
        _object(request, {"id", "revision", "asset", "display_name", "normalization", "default_source", "sources"},
                "数据集登记")
        asset, name = request.get("asset"), request.get("display_name")
        if (not isinstance(name, str) or not name.strip() or len(name) > 160
                or not name.isprintable() or contains_secret(request)):
            raise ValueError("请填写有效的数据集显示名称，配置中不能包含凭据。")
        normalization = request.get("normalization")
        _object(normalization, {"plugin", "settings"}, "Normalization")
        plugin, settings = normalization.get("plugin"), normalization.get("settings", {})
        registry = create_registry()
        if plugin not in registry.names("normalization"):
            raise ValueError("请选择已安装的 Normalization 插件。")
        if not isinstance(settings, dict) or NORMALIZATION_OPTIONS & settings.keys() or not _safe_settings(settings):
            raise ValueError("Normalization 登记参数只能包含数据设置。Tokenizer 和多轮行为由场景指定。")
        validate_registration_settings(plugin, settings, registry.resolve("normalization", plugin).settings_parser)
        scopes, default = request.get("sources"), request.get("default_source")
        if (not isinstance(scopes, dict) or not isinstance(default, str) or default not in scopes
                or not all(_SOURCE_ID.fullmatch(key) for key in scopes)):
            raise ValueError("请设置有效的读取范围及默认项。范围名可用字母、数字、下划线和连字符。")
        entry = self._entry(asset)
        for source in scopes.values():
            _loader_settings(source, entry, check=True)
        items = self.items()
        identifier = request.get("id")
        if identifier is not None:
            existing = self._registered(items, identifier, request.get("revision"))
            if existing["asset"] != asset:
                raise ValueError("固定的数据集 ID 不能更换资源，请为新资源单独登记。")
        else:
            if any(item["asset"] == asset for item in items):
                raise web.HTTPConflict(text="该资源已有数据集登记，请编辑已有登记。")
            identifier = uuid4().hex
        record = {"id": identifier, "asset": asset, "display_name": name.strip(),
                  "normalization": {"plugin": plugin, "settings": settings},
                  "default_source": default, "sources": scopes}
        record["revision"] = hashlib.sha256(orjson.dumps(record, option=orjson.OPT_SORT_KEYS)).hexdigest()
        self.directory.mkdir(mode=0o700, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as stream:
            temporary = Path(stream.name)
        try:
            temporary.write_bytes(orjson.dumps(record))
            os.replace(temporary, self.directory / f"{identifier}.json")
        finally:
            temporary.unlink(missing_ok=True)
        return record

    @staticmethod
    def _registered(items, identifier, revision):
        item = next((entry for entry in items if entry["id"] == identifier), None)
        if item is None:
            raise ValueError("数据集登记不存在，请重新选择。")
        if item["revision"] != revision:
            raise web.HTTPConflict(text="数据集登记已修改，请刷新场景后重新选择。")
        return item

    def selected(self, selection):
        """Resolve a versioned selection before evaluating adapter-dependent controls."""
        if selection is None:
            return None
        _object(selection, {"id", "revision", "source"}, "数据集选择")
        if "id" not in selection:
            return None  # A fixed-data template supplies its own ID at bind time.
        return self._registered(self.items(), selection["id"], selection.get("revision"))

    def delete(self, request):
        _object(request, {"id", "revision"}, "删除数据集登记")
        item = self._registered(self.items(), request.get("id"), request.get("revision"))
        (self.directory / f"{item['id']}.json").unlink()
        return {"removed": True}

    def remove_asset(self, asset):
        for item in self.items():
            if item["asset"] == asset:
                (self.directory / f"{item['id']}.json").unlink(missing_ok=True)

    def preview(self, policy):
        choices = []
        for item in self.items():
            if not self.compatible(item, policy):
                continue
            fixed_source = policy.get("source")
            scopes = item["sources"]
            if fixed_source and fixed_source not in scopes:
                continue
            try:
                entry = self._entry(item["asset"])
            except (OSError, ValueError):
                continue
            sources = []
            for name, source in scopes.items():
                if fixed_source and name != fixed_source:
                    continue
                try:
                    settings = _loader_settings(source, entry, check=False)
                except (OSError, ValueError):
                    continue
                paths = settings.get("data_files", settings["dataset"])
                sources.append({"id": name, "split": settings["split"],
                                "paths": paths if isinstance(paths, list) else [paths],
                                "recursive": settings.get("recursive", False)})
            if not sources:
                continue
            default = fixed_source or item["default_source"]
            if not any(source["id"] == default for source in sources):
                default = sources[0]["id"]
            choices.append({"id": item["id"], "revision": item["revision"], "display_name": item["display_name"],
                            "normalization": item["normalization"]["plugin"], "sources": sources,
                            "default_source": default})
        return {"fixed": "fixed" in policy, "items": choices}

    @staticmethod
    def compatible(item, policy):
        return (item["id"] == policy.get("fixed") if "fixed" in policy
                else item["normalization"]["plugin"] in policy["accepts"])

    def bind(self, template, selection):
        policy = template.dataset_policy
        fixed = policy.get("fixed")
        items = self.items()
        if selection is None and fixed:
            # A fully specified fixed scenario also works without a form submission.
            match = next((item for item in items if item["id"] == fixed), None)
            selection = {"revision": match["revision"]} if match else {}
        elif selection is None:
            raise ValueError("请从列表中选择已登记的数据集。")
        _object(selection, {"id", "revision", "source"}, "数据集选择")
        item = self._registered(items, selection.get("id", fixed), selection.get("revision"))
        if not self.compatible(item, policy):
            raise ValueError("该模板与所选数据集的 Normalization 不兼容。")
        fixed_source = policy.get("source")
        scope = selection.get("source", fixed_source or item["default_source"])
        if not isinstance(scope, str) or scope not in item["sources"] or (fixed_source and scope != fixed_source):
            raise ValueError("该模板没有这个数据集读取范围。")
        entry = self._entry(item["asset"])
        loader = _loader_settings(item["sources"][scope], entry, check=True)
        pipeline = template.config["pipeline"]
        pipeline["loader"].setdefault("settings", {}).update(loader)
        normalization = pipeline["normalization"]
        normalization["plugin"] = item["normalization"]["plugin"]
        data_settings = item["normalization"]["settings"]
        scene_settings = normalization.setdefault("settings", {})
        if overlap := scene_settings.keys() & data_settings.keys():
            names = ", ".join(sorted(overlap))
            raise ValueError(f"场景和数据集重复设置了 Normalization 参数 {names}。")
        scene_settings.update(data_settings)
        for key, value in policy.get("normalization_defaults", {}).get(normalization["plugin"], {}).items():
            scene_settings.setdefault(key, value)
        # The rendered parameters may include runtime paths. Only persist the managed, credential-free portion.
        return {"id": item["id"], "display_name": item["display_name"], "revision": item["revision"],
                "source": scope, "normalization": item["normalization"]}
