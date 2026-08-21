from __future__ import annotations

from collections.abc import Mapping


_SENSITIVE_KEYS = frozenset(
    (
    "authorization",
    "authorizationheaders",
    "access_token",
    "accesstoken",
    "api_key",
    "apikey",
    "credential",
    "credentials",
    "password",
    "secret",
    "hmac_key",
    "hmackey",
    "prompt",
    "promptbody",
    "response",
    "responsebody",
    "responsepayload",
    "payload",
    "media",
    "mediabytes",
    "headers",
    "body",
    "extra_body",
    "extra_headers",
    )
)


def sanitize_persisted(value: object) -> object:
    """Copy a value while dropping payload and credential-bearing fields."""

    if isinstance(value, Mapping):
        result = {}
        for key, item in value.items():
            name = str(key).strip().lower().replace("-", "_")
            compact = "".join(character for character in name if character.isalnum())
            sensitive = (
                name in _SENSITIVE_KEYS
                or compact in _SENSITIVE_KEYS
                or compact.startswith(
                    ("prompt", "response", "secret", "credential", "authorization")
                )
                or compact.endswith(("password", "secret", "credential", "credentials"))
            )
            if sensitive:
                if name == "extra_headers" and isinstance(item, Mapping):
                    result["extra_header_names"] = sorted(str(header) for header in item)
                    continue
                if name.endswith("_names") and "header" in name:
                    result[str(key)] = sorted(str(header) for header in item or ())
                continue
            result[str(key)] = sanitize_persisted(item)
        return result
    if isinstance(value, (list, tuple, set, frozenset)):
        return [sanitize_persisted(item) for item in value]
    return value


def redacted_error(error: BaseException) -> str:
    """Return a stable diagnostic that cannot retain request or response content."""

    error_type = type(error).__name__ or "BaseException"
    return f"{error_type} (details redacted)"


def redacted_diagnostic(value: object) -> str:
    """Convert an untrusted diagnostic value into a payload-free message."""

    if isinstance(value, BaseException):
        return redacted_error(value)
    return redacted_error(RuntimeError(str(value)))


def persisted_error(error: BaseException) -> str:
    """Keep harmless operational text while removing payload-bearing details."""

    if hasattr(error, "in_flight") and hasattr(error, "timeout_s"):
        return (
            "drain timeout: "
            f"in_flight={int(error.in_flight)} timeout_s={float(error.timeout_s):g}"
        )
    message = str(error)
    lowered = message.lower()
    if any(
        marker in lowered
        for marker in (
            "prompt",
            "response",
            "credential",
            "authorization",
            "bearer",
            "header",
            "media",
            "payload",
            "request body",
        )
    ):
        return redacted_error(error)
    return message or redacted_error(error)


__all__ = [
    "redacted_diagnostic",
    "persisted_error",
    "redacted_error",
    "sanitize_persisted",
]
