import re
from collections.abc import Mapping, Sequence

from perf_benchmark.core.redaction import is_sensitive_key


REDACTED = "**********"


def redact_mapping(
    value: Mapping[str, object], *, secret_values: list[str] | None = None
) -> dict[str, object]:
    return {
        str(key): _redact(str(key), item, secret_values) for key, item in value.items()
    }


def redact_diagnostic(message: str, secrets: Sequence[str] = ()) -> str:
    for secret in sorted(set(secrets), key=len, reverse=True):
        if secret and secret != REDACTED:
            message = message.replace(secret, REDACTED)
    if message.casefold().strip() == "response timeout":
        return message
    if is_sensitive_key(message.replace(REDACTED, "")):
        return "sensitive detail redacted"
    return message


def _redact(key: str, value: object, secret_values: list[str] | None) -> object:
    normalized_key = key.casefold().replace("_", "").replace("-", "").replace(" ", "")
    if normalized_key == "extraheaders" and isinstance(value, Mapping):
        if secret_values is not None:
            secret_values.extend(_strings(value))
        return {str(header): REDACTED for header in value}
    if is_sensitive_key(key):
        if secret_values is not None:
            secret_values.extend(_strings(value))
        return REDACTED
    if isinstance(value, Mapping):
        return {
            str(child): _redact(str(child), item, secret_values)
            for child, item in value.items()
        }
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_redact("", item, secret_values) for item in value]
    return value


def _strings(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        credential = re.match(r"(?:basic|bearer|token)\s+(.+)", value, re.IGNORECASE)
        if credential is not None:
            return (value, credential.group(1))
        return (value,)
    if isinstance(value, Mapping):
        values = value.values()
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        values = value
    else:
        return ()
    return tuple(secret for item in values for secret in _strings(item))
