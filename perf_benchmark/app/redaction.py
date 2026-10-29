"""Credential detection for body-free application projections."""

import json
import re

_LEAK = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|[a-z][a-z0-9+.-]*://[^\s/@]+:[^\s/@]+@"
    r"|\bbearer\s+\S+"
    r"|\bauthorization\b"
    r"|\bsk-[A-Za-z0-9_-]{8,}\b",
    re.IGNORECASE,
)


def contains_secret(value) -> bool:
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=False)
        except TypeError:
            return False
    return _LEAK.search(text) is not None
