"""Operator-facing TUI errors. Payload-bearing details stay Chassis-redacted."""

from __future__ import annotations

import json
from pathlib import Path

from perf_benchmark.core.errors import ProfilePreparationError


def format_tui_error(
    exc: BaseException,
    *,
    dataset_plugin: str = "",
    dataset_path: str = "",
) -> str:
    """Turn a run/config exception into TUI text with a next action when possible."""

    message = str(exc)
    if not isinstance(exc, ProfilePreparationError):
        return message
    identity = str(exc.context.get("profile_identity") or "")
    bound = identity.split("@", 1)[0]
    suggested = suggest_profile_from_source(dataset_path)
    lines = [message]
    if suggested and suggested != bound and suggested not in dataset_plugin:
        lines.append(
            f"This file looks like Dataset Profile {suggested}, not {bound or dataset_plugin or 'the selected Profile'}."
        )
        lines.append(f"/edit → Dataset Plugin → {suggested}")
    else:
        lines.append(
            "/edit → Dataset Plugin and pick a Profile whose fields match this file."
        )
    return "\n".join(lines)


def suggest_profile_from_source(path: str) -> str | None:
    """Best-effort Profile guess from the first JSON object in a local file."""

    candidate = Path(path)
    if not path or not candidate.is_file():
        return None
    try:
        with candidate.open(encoding="utf-8") as handle:
            for _ in range(32):
                line = handle.readline()
                if not line:
                    break
                text = line.strip()
                if not text:
                    continue
                row = json.loads(text)
                if isinstance(row, dict):
                    return _profile_from_keys({str(key) for key in row})
                return None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return None


def _profile_from_keys(keys: set[str]) -> str | None:
    if "question" in keys and keys & {"human_answers", "chatgpt_answers"}:
        return "openqa"
    if "messages" in keys:
        return "openai-messages"
    if keys & {"conversations", "conversation"}:
        return "sharegpt"
    if "instruction" in keys and "output" in keys:
        return "alpaca"
    if "canonical_solution" in keys:
        return "humaneval"
    if "problem" in keys and "solution" in keys:
        return "math500"
    if "question" in keys and "answer" in keys:
        return "gsm8k"
    return None
