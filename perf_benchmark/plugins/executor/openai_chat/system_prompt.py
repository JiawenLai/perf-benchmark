"""Run-level system prompt for structured chat bodies.

Aligned with AIPerf PR #1328 at 3fc7d4c542. Snapshot bodies are sent
byte-for-byte and cannot carry this prompt, so the combination is rejected
instead of dropped.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, replace
from pathlib import Path

from perf_benchmark.core.profiles import RequestProfile


logger = logging.getLogger("perf_benchmark.plugins.executor.openai_chat")

SYSTEM_PROMPT_JOIN_SEP = "\n\n"

VERBATIM_SYSTEM_PROMPT_ERROR = (
    "system_prompt/system_prompt_file is incompatible with a dataset whose "
    "turns send verbatim request bodies (context_mode=snapshot; the raw_payload "
    "equivalent). Any such turn is enough. Those payloads are sent byte-for-byte, "
    "bypassing the payload formatting that puts the system message on the wire, "
    "so the prompt would be silently dropped. Prefix-cache hit rate and TTFT would "
    "measure a prompt the server never saw. Either author the system message "
    "directly into the trace body, or use structured turns (context_mode recorded "
    "or live)."
)


def parse_system_prompt_settings(parsed: dict) -> None:
    text = parsed.get("system_prompt")
    path = parsed.get("system_prompt_file")
    if text is None and path is None:
        parsed["system_prompt"] = None
        parsed["system_prompt_file"] = None
        return
    if text is not None and path is not None:
        raise ValueError("system_prompt and system_prompt_file are mutually exclusive")
    if path is None:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("system_prompt must be non-empty text")
        parsed["system_prompt_file"] = None
        return
    if not isinstance(path, str) or not path.strip():
        raise ValueError("system_prompt_file must be a non-empty path")
    parsed["system_prompt"] = None


def read_system_prompt_file(path: Path) -> str:
    if not path.is_file():
        raise ValueError(f"system_prompt_file does not exist: {path}")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"system_prompt_file is unreadable: {path}") from exc
    if not text.strip():
        raise ValueError(f"system_prompt_file is empty: {path}")
    return text


def resolve_system_prompt(settings, base_dir: Path | None) -> str | None:
    text = settings.get("system_prompt")
    raw_path = settings.get("system_prompt_file")
    if raw_path:
        file = Path(raw_path).expanduser()
        if not file.is_absolute():
            file = (base_dir or Path.cwd()) / file
        return read_system_prompt_file(file)
    return text


def reject_verbatim_system_prompt(prompt: str | None, context_modes) -> None:
    if not prompt:
        return
    if any(mode == "snapshot" for mode in context_modes):
        raise ValueError(VERBATIM_SYSTEM_PROMPT_ERROR)


def prepend_system_text(prefix: str, content):
    """Prepend ``prefix`` without mutating the authored content object."""
    if isinstance(content, dict):
        content = [content]
    if isinstance(content, list):
        return [{"type": "text", "text": prefix + SYSTEM_PROMPT_JOIN_SEP}, *content]
    if isinstance(content, str):
        return f"{prefix}{SYSTEM_PROMPT_JOIN_SEP}{content}" if content else prefix
    if content is not None:
        logger.warning(
            "dropping authored system content of unsupported type %s while merging "
            "the system prompt; expected str, dict, or list of content parts",
            type(content).__name__,
        )
    return prefix


def _text_len(content) -> int:
    if isinstance(content, str):
        return len(content)
    if isinstance(content, dict):
        content = [content]
    if not isinstance(content, list):
        return 0
    total = 0
    for part in content:
        if isinstance(part, dict) and isinstance(part.get("text"), str):
            total += len(part["text"])
    return total


def _dump_message(message: dict) -> bytes:
    return json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode()


@dataclass(frozen=True, slots=True)
class SystemPromptMerge:
    messages: tuple
    dropped: tuple
    added_messages: int
    added_system_chars: int
    added_text_chars: int


def merge_system_prompt(messages, prompt: str) -> SystemPromptMerge:
    """Return message segments with one system carrier.

    The run-level prompt is inserted as the leading system message, or
    prepended to an authored leading system message. Original payload views
    that are replaced are returned in ``dropped`` and are not part of the
    result. Callers release those views; stored dataset bytes are not rewritten.
    """
    if not messages:
        raise ValueError("structured chat request has no messages")
    first = messages[0]
    payload = json.loads(bytes(first))
    if not isinstance(payload, dict):
        raise ValueError("structured chat message must be a JSON object")
    if payload.get("role") != "system":
        encoded = _dump_message({"role": "system", "content": prompt})
        return SystemPromptMerge(
            (encoded, *messages),
            (),
            1,
            len(prompt),
            len(prompt),
        )
    original = payload.get("content")
    merged = dict(payload)
    merged["content"] = prepend_system_text(prompt, original)
    added = _text_len(merged["content"]) - _text_len(original)
    return SystemPromptMerge(
        (_dump_message(merged), *messages[1:]),
        (first,),
        0,
        added,
        added,
    )


def apply_system_profile(
    profile: RequestProfile, merge: SystemPromptMerge | None
) -> RequestProfile:
    """Count injected system text. Token estimates stay unavailable."""
    if merge is None:
        return profile

    def add(current, delta):
        return None if current is None else current + delta

    return replace(
        profile,
        message_count=add(profile.message_count, merge.added_messages),
        system_chars=add(profile.system_chars, merge.added_system_chars),
        text_chars=add(profile.text_chars, merge.added_text_chars),
        system_tokens_estimate=None,
    )
