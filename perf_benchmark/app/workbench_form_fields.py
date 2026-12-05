"""Scalar fields declared by a workbench YAML template."""

import re


DEFAULT_SCENARIO_SEED = 2026
MARKERS = {
    f"<| {kind}{suffix} |>": (kind, not suffix)
    for kind in ("STR", "INT", "FLOAT", "BOOL", "INT[]", "FLOAT[]", "STR[]", "TOKENS")
    for suffix in ("", "?")
}
RESERVED = re.compile(
    r"<\|(?:\s*(?:PAD|(?:STR|INT|FLOAT)(?:\[\])?|BOOL|TOKENS)\??(?:=[^|\n]*)?\s*|\s+[A-Za-z_][A-Za-z0-9_]*(?:\[\])?\??\s+)\|>"
)
_DEFAULT = re.compile(r"<\| (INT|BOOL|TOKENS)\?=([^ |]+) \|>")
TOKEN_PATTERN = "[1-9][0-9]{0,15}[Kk]?"


def token_count(value):
    if isinstance(value, str):
        value = value.strip()
        if re.fullmatch(TOKEN_PATTERN, value):
            value = int(value[:-1]) * 1024 if value[-1] in "Kk" else int(value)
    if type(value) is not int or not 0 < value < 2**53:
        raise ValueError("Token 数需要填写正整数，也可以填写 4K 这样的整数倍数（1K = 1024）。")
    return value


def template_field(marker, pointer, hint, descriptor=None):
    if not isinstance(marker, str):
        raise ValueError(f"字段 {pointer} 需要有效的类型占位符。")
    default = None
    declaration = MARKERS.get(marker)
    if match := _DEFAULT.fullmatch(marker):
        kind, raw = match.groups()
        declaration = (kind, False)
        if kind == "TOKENS":
            token_count(raw)
            default = raw
        elif kind == "BOOL" and raw in ("true", "false"):
            default = raw == "true"
        elif (
            kind == "INT"
            and re.fullmatch(r"-?(?:0|[1-9][0-9]{0,15})", raw)
            and abs(int(raw)) < 2**53
        ):
            default = int(raw)
        else:
            raise ValueError(f"字段 {pointer} 的占位符默认值无效。")
    if declaration is None:
        if descriptor is not None or RESERVED.search(marker):
            raise ValueError(f"字段 {pointer} 含无效占位符；占位符必须独占字段值。")
        return None
    kind, required = declaration
    field = {"kind": kind, "required": required, "hint": hint}
    if default is not None:
        field["default"] = default
    if kind == "TOKENS":
        field["pattern"] = TOKEN_PATTERN
    if descriptor is not None:
        label = descriptor.get("label")
        if (
            set(descriptor) - {"$field", "label", "options"}
            or not isinstance(label, str)
            or not label.strip()
        ):
            raise ValueError(f"字段 {pointer} 需要显示名称和有效的表单声明。")
        field["label"] = label
        if "options" in descriptor:
            options = descriptor["options"]
            if (
                kind != "BOOL"
                or not isinstance(options, dict)
                or len(options) != 2
                or not all(
                    type(key) is bool and isinstance(text, str) and text.strip()
                    for key, text in options.items()
                )
                or len(set(options.values())) != 2
            ):
                raise ValueError(f"字段 {pointer} 需要为 false 和 true 各指定一个不同的选项名称。")
            field["options"] = [{"value": key, "label": text} for key, text in options.items()]
    return field
