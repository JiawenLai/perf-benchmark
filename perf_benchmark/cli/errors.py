from __future__ import annotations

import os


class CliInputError(Exception):
    """Invalid CLI, configuration, or declared input at a command boundary."""


def redact_runtime_secrets(value: object) -> str:
    text = str(value)
    for name in (
        "PERF_TARGET_API_KEY",
        "PERF_MYSQL_HOST",
        "PERF_MYSQL_PORT",
        "PERF_MYSQL_USER",
        "PERF_MYSQL_PASSWORD",
        "PERF_MYSQL_DB",
    ):
        secret = os.getenv(name)
        if secret:
            text = text.replace(secret, "[redacted]")
    return text
