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
