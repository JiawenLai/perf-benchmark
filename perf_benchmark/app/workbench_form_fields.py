"""Scalar fields declared by a workbench YAML template."""

import math
import re


DEFAULT_SCENARIO_SEED = 2026
MARKERS = {
    f"<| {kind}{suffix} |>": (kind, not suffix)
    for kind in ("STR", "INT", "FLOAT", "BOOL", "INT[]", "FLOAT[]", "STR[]", "TOKENS", "DURATION")
    for suffix in ("", "?")
}
RESERVED = re.compile(
    r"<\|(?:\s*(?:PAD|(?:STR|INT|FLOAT)(?:\[\])?|BOOL|TOKENS|DURATION)\??(?:=[^|\n]*)?\s*|\s+[A-Za-z_][A-Za-z0-9_]*(?:\[\])?\??\s+)\|>"
)
_DEFAULT = re.compile(r"<\| ((?:INT|FLOAT)(?:\[\])?|BOOL|TOKENS|DURATION)\?=([^ |]+) \|>")
TOKEN_PATTERN = "[1-9][0-9]{0,15}[Kk]?"
DURATION_PATTERN = r"[0-9]+(?:\.[0-9]+)?[smhd]?"


def token_count(value):
    if isinstance(value, str):
        value = value.strip()
        if re.fullmatch(TOKEN_PATTERN, value):
            value = int(value[:-1]) * 1024 if value[-1] in "Kk" else int(value)
    if type(value) is not int or not 0 < value < 2**53:
        raise ValueError("Token 数需要填写正整数，也可以填写 4K 这样的整数倍数（1K = 1024）。")
    return value


def duration_seconds(value):
    if isinstance(value, str) and re.fullmatch(DURATION_PATTERN, value.strip()):
        numeric = value.strip().rstrip("smhd")
        unit = value.strip()[len(numeric):]
        value = float(numeric) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[unit]
    if type(value) not in (int, float) or not 0 < value < 2**53:
        raise ValueError("请输入正的运行时长，例如 30s、20m、2h 或 7d。")
    return value


def _default_value(kind, raw):
    if kind == "TOKENS":
        token_count(raw)
        return raw
    if kind == "DURATION":
        duration_seconds(raw)
        return raw
    if kind.endswith("[]"):
        return [_default_value(kind[:-2], part) for part in raw.split(",")]
    if kind == "INT" and re.fullmatch(r"-?(?:0|[1-9][0-9]{0,15})", raw) and abs(int(raw)) < 2**53:
        return int(raw)
    if kind == "FLOAT" and re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", raw):
        value = float(raw)
        if math.isfinite(value):
            return value
    if kind == "BOOL" and raw in ("true", "false"):
        return raw == "true"
    raise ValueError("占位符默认值无效。")


def template_field(marker, pointer, hint, descriptor=None):
    if not isinstance(marker, str):
        raise ValueError(f"字段 {pointer} 需要有效的类型占位符。")
    default = None
    declaration = MARKERS.get(marker)
    if match := _DEFAULT.fullmatch(marker):
        kind, raw = match.groups()
        declaration = (kind, False)
        try:
            default = _default_value(kind, raw)
        except ValueError:
            raise ValueError(f"字段 {pointer} 的占位符默认值无效。") from None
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
    if kind == "DURATION":
        field["pattern"] = DURATION_PATTERN
    if descriptor is not None:
        label = descriptor.get("label")
        if (
            set(descriptor) - {"$field", "label", "options", "advanced"}
            or type(descriptor.get("advanced", False)) is not bool
            or not isinstance(label, str)
            or not label.strip()
        ):
            raise ValueError(f"字段 {pointer} 需要显示名称和有效的表单声明。")
        field["label"] = label
        if descriptor.get("advanced"):
            field["advanced"] = True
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
