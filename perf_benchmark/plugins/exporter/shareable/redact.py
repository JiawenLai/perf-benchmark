"""Default redaction for text that leaves the process in a shareable report.

The external field whitelist is TBD. These rules always run, including on text
that was already copied from ResultReader. They do not decide which fields are
selected. Git SHAs and other bare hex fingerprints are left intact.
"""

from __future__ import annotations

import re

_USERINFO = re.compile(
    r"(?P<scheme>[a-z][a-z0-9+.-]*://)[^/\s:@]+(?::[^/\s@]*)?@",
    re.IGNORECASE,
)
_FILE_URL = re.compile(r"file://\S+", re.IGNORECASE)
_LOCAL_PATH = re.compile(
    r"(?<![\w:/])/(?:home|Users|tmp|private|root|var|opt|mnt|workspace|Volumes)"
    r"(?:/[^\s\"'`<>|]*)?"
    r"|[A-Za-z]:\\[^\s\"'`<>|]*"
)
_PEM = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"
)
_BEARER = re.compile(r"(?i)\bbearer\s+\S+")
_SK = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b")
_AWS = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
_GITHUB = re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b")
_SLACK = re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")
_ASSIGNMENT = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|secret|password|token|authorization)"
    r"\s*[=:]\s*(?!bearer\b)\S+"
)


def redact_text(value: str) -> str:
    """Strip URL userinfo, local paths, and obvious secrets from one string."""
    text = _PEM.sub("[REDACTED_KEY]", value)
    text = _USERINFO.sub(r"\g<scheme>", text)
    text = _FILE_URL.sub("file://[REDACTED_PATH]", text)
    text = _BEARER.sub("Bearer [REDACTED]", text)
    text = _ASSIGNMENT.sub(r"\1=[REDACTED]", text)
    text = _SK.sub("[REDACTED_KEY]", text)
    text = _AWS.sub("[REDACTED_KEY]", text)
    text = _GITHUB.sub("[REDACTED_KEY]", text)
    text = _SLACK.sub("[REDACTED_KEY]", text)
    text = _LOCAL_PATH.sub("[REDACTED_PATH]", text)
    return text
