"""Resolve the active native YAML for a launch method, preserving field marks and aliases."""

import re

import yaml


_ID = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{0,47}")
_STRING = "tag:yaml.org,2002:str"


def _mapping(node):
    if not isinstance(node, yaml.MappingNode):
        raise ValueError("模板选项需要使用 YAML 对象。")
    result = {}
    for key, value in node.value:
        if key.tag != _STRING or key.value in result:
            raise ValueError("模板选项的字段名必须是唯一的字符串。")
        result[key.value] = (key, value)
    return result


def _member(node, name):
    if isinstance(node, yaml.MappingNode):
        for key, value in node.value:
            if key.tag == _STRING and key.value == name:
                return value
    return None


def _with_items(node, items):
    return yaml.MappingNode(node.tag, list(items), node.start_mark, node.end_mark, node.flow_style)


def _overlay(base, patch, visited):
    """Mappings merge, sequences and field descriptors replace, null omits a setting."""
    if (not isinstance(patch, yaml.MappingNode)
            or _member(base, "$field") is not None or _member(patch, "$field") is not None):
        return patch
    if patch in visited:
        raise ValueError("表单模板只能复用标量或字段声明。")
    visited.add(patch)
    merged = _mapping(base) if isinstance(base, yaml.MappingNode) else {}
    for name, (key, value) in _mapping(patch).items():
        if value.tag == "tag:yaml.org,2002:null":
            merged.pop(name, None)
        else:
            previous = merged.get(name)
            merged[name] = (key, _overlay(previous[1] if previous else None, value, visited))
    return _with_items(patch, merged.values())


def option_patches(root):
    """Include every branch in shared-source credential checks, even when inactive."""
    metadata = _member(root, "workbench")
    if metadata is not None:
        _mapping(metadata)
    options = _member(metadata, "controls")
    patches = {}
    if options is not None:
        for key, (_, control) in _mapping(options).items():
            _mapping(control)
            for name, (_, option) in _mapping(_member(control, "options")).items():
                patch = _mapping(option).get("apply")
                if patch is not None:
                    overrides = _mapping(patch[1])
                    if overrides.keys() - {"pipeline", "application", "hooks", "observation", "generate_dataset", "workbench"}:
                        raise ValueError("选项只能修改场景的运行配置。")
                    if "workbench" in overrides:
                        policy = _mapping(overrides["workbench"][1])
                        if set(policy) != {"dataset"} or set(_mapping(policy["dataset"][1])) != {"normalization_defaults"}:
                            raise ValueError("选项只允许补充已登记适配器的缺省参数。")
                    patches[key, name] = patch[1]
    return patches


def _label(value):
    return isinstance(value, str) and value.strip() and value.isprintable() and len(value) <= 160


def _options(controls, requested, adapter, accepts, *, strict):
    if not isinstance(controls, dict) or not isinstance(requested, dict) or requested.keys() - controls.keys():
        raise ValueError("场景选项无效，请重新选择测试方法。")
    active, declared = {}, {}
    for key, rule in controls.items():
        if (not isinstance(key, str) or not _ID.fullmatch(key) or not isinstance(rule, dict)
                or rule.keys() - {"label", "when", "advanced", "options"} or not _label(rule.get("label"))
                or type(rule.get("advanced", False)) is not bool):
            raise ValueError("请检查模板选项的名称、显示文字和设置。")
        conditions, choices = rule.get("when", {}), rule.get("options")
        if not isinstance(conditions, dict) or not isinstance(choices, dict) or not choices:
            raise ValueError("模板选项需要有效的条件和可选值。")
        visible = True
        for parent, condition in conditions.items():
            values = condition if isinstance(condition, list) else [condition]
            if (parent not in declared or not values
                    or any(not isinstance(v, str) or v not in declared[parent] for v in values)):
                raise ValueError("显示条件只能引用之前声明的选项和值。")
            visible &= parent in active and active[parent]["value"] in values
        available = {}
        for value, choice in choices.items():
            if (not isinstance(value, str) or not _ID.fullmatch(value) or not isinstance(choice, dict)
                    or choice.keys() - {"label", "adapters", "exclude_adapters", "apply"} or not _label(choice.get("label"))):
                raise ValueError("模板选项需要字符串标识和显示文字。")
            only, excluded = choice.get("adapters"), choice.get("exclude_adapters", [])
            for selector in ("adapters", "exclude_adapters"):
                if selector in choice and (not isinstance(choice[selector], list)
                        or any(not isinstance(n, str) or n not in accepts for n in choice[selector])):
                    raise ValueError("选项引用了不兼容的适配器。")
            if visible and (only is None or adapter in only) and adapter not in excluded:
                available[value] = choice["label"]
        declared[key] = choices
        wanted = requested.get(key)
        if key in requested and (not isinstance(wanted, str) or wanted not in choices
                                 or (strict and wanted not in available)):
            raise ValueError("所选参数不适用于当前数据集或测试方法。")
        if available:
            active[key] = {"label": rule["label"], "value": wanted if wanted in available else next(iter(available)),
                           "options": [{"value": v, "label": label} for v, label in available.items()]}
            if rule.get("advanced"):
                active[key]["advanced"] = True
    return active


def resolve_method(root, config, adapter, requested, *, strict):
    metadata = config.get("workbench") if isinstance(config, dict) else None
    if not isinstance(metadata, dict) or "group" not in metadata:
        if requested is not None and requested != {}:
            raise ValueError("该场景没有可选择的测试方式。")
        return root, config, None, {}
    group = metadata["group"]
    if (group not in ("dataset", "generated") or metadata.keys() - {"group", "controls", "dataset"}
            or ("dataset" in metadata) != (group == "dataset") or ("generate_dataset" in config) != (group == "generated")):
        raise ValueError("测试方法需要登记数据集或生成配方。")
    policy = metadata.get("dataset", {})
    if not isinstance(policy, dict) or (group == "dataset" and not isinstance(policy.get("accepts"), list)):
        raise ValueError("请检查测试方法的数据集声明。")
    controls = _options(metadata.get("controls", {}), {} if requested is None else requested,
                        adapter, policy.get("accepts", []), strict=strict)
    patches = option_patches(root)
    result = _mapping(root)
    meta_key, meta_node = result.pop("workbench")
    if group == "dataset":
        dataset = _mapping(meta_node)["dataset"]
        result["workbench"] = (meta_key, _with_items(meta_node, [dataset]))
    root = _with_items(root, result.values())
    for key, control in controls.items():
        patch = patches.get((key, control["value"]))
        if patch is not None:
            root = _overlay(root, patch, set())
    # Keep a field shared with adapter defaults at its user-facing pipeline/Hook location.
    items = _mapping(root)
    if "workbench" in items:
        metadata = items.pop("workbench")
        root = _with_items(root, [*items.values(), metadata])
    loader = yaml.SafeLoader("")
    try:
        config = loader.construct_document(root)
    finally:
        loader.dispose()
    return root, config, group, controls
