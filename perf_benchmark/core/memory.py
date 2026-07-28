import math

BYTES_PER_MB = 1024 * 1024


def mb_to_bytes(value: int | float, field_name: str) -> int:
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"{field_name} must be finite")
    byte_value = value * BYTES_PER_MB
    if isinstance(byte_value, float) and not math.isfinite(byte_value):
        raise ValueError(f"{field_name} is too large")
    integer_bytes = int(byte_value)
    if integer_bytes != byte_value:
        raise ValueError(f"{field_name} must resolve to an exact integer byte limit")
    return integer_bytes


def format_mb(byte_count: int) -> str:
    return f"{byte_count / BYTES_PER_MB:.9f}"


def normalize_legacy_memory(value, mb_name: str, bytes_name: str):
    if not isinstance(value, dict):
        return value
    data = dict(value)
    if mb_name in data and bytes_name in data:
        raise ValueError(f"{mb_name} cannot be combined with legacy {bytes_name}")
    legacy_bytes = data.get(bytes_name)
    if type(legacy_bytes) is int and legacy_bytes > 0:
        legacy_mb = legacy_bytes / BYTES_PER_MB
        if mb_to_bytes(legacy_mb, mb_name) != legacy_bytes:
            raise ValueError(f"legacy {bytes_name} cannot be represented exactly in MB")
        data.pop(bytes_name)
        data[mb_name] = legacy_mb
    return data
