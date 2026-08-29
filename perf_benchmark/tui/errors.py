"""Operator-facing TUI errors. Payload-bearing details stay Chassis-redacted."""

from __future__ import annotations

import json
from pathlib import Path

from perf_benchmark.core.errors import DatasetProviderError, SupplyCalibrationError
from perf_benchmark.core.runtime import DrainTimeoutError


def format_tui_error(
    exc: BaseException,
    *,
    dataset_plugin: str = "",
    dataset_path: str = "",
) -> str:
    """Turn a run/config exception into TUI text with a next action when possible."""

    message = str(exc)
    if isinstance(exc, DrainTimeoutError):
        return "\n".join(
            (
                message,
                f"The last in-flight request was still generating when the {exc.timeout_s:g}s trial drain ended.",
                "This run did not send max_tokens, so the target keeps decoding until it stops on its own.",
            )
        )
    if isinstance(exc, SupplyCalibrationError):
        return "\n".join(
            (
                message,
                "This is a client-side Data Supply Envelope check, not a target SLO.",
                "The selected pool was larger than one prefetch window, so the feed had to sustain a 2× row/byte rate.",
                "Raise dataset.prefetch_units / prefetch_mb so the selected pool fits, or lower concurrency.",
            )
        )
    if not isinstance(exc, DatasetProviderError):
        return message
    identity = str(exc.context.get("dataset_identity") or "")
    suggested = suggest_dataset_plugin_from_source(dataset_path)
    lines = [message]
    if suggested and suggested not in dataset_plugin:
        lines.append(
            f"This file looks like Dataset Plugin {suggested}, not {dataset_plugin or identity or 'the selected plugin'}."
        )
        lines.append(f"/edit → Dataset Plugin → {suggested}")
    else:
        lines.append(
            "/edit → Dataset Plugin and pick one whose fields match this file."
        )
    return "\n".join(lines)


def suggest_dataset_plugin_from_source(path: str) -> str | None:
    """Best-effort Dataset Plugin guess from the first JSON object in a local file."""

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
                    return _dataset_plugin_from_keys({str(key) for key in row})
                return None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return None


def _dataset_plugin_from_keys(keys: set[str]) -> str | None:
    if "question" in keys and keys & {"human_answers", "chatgpt_answers"}:
        return "openqa-dataset"
    if "messages" in keys:
        return "openai-messages-dataset"
    if keys & {"conversations", "conversation"}:
        return "sharegpt-dataset"
    if "instruction" in keys and "output" in keys:
        return "alpaca-dataset"
    if "canonical_solution" in keys:
        return "humaneval-dataset"
    if "problem" in keys and "solution" in keys:
        return "math500-dataset"
    if "question" in keys and "answer" in keys:
        return "gsm8k-dataset"
    return None
