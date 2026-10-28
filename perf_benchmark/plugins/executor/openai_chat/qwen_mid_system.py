"""Opt-in Qwen3.5 template for non-leading system messages.

Qwen/Qwen3.5-4B's stock chat template raises ``System message must be at the
beginning.`` when ``role`` is ``system`` after the first message. vLLM 0.29
reads a request ``chat_template``. SGLang 0.5.20 forwards
``chat_template_kwargs`` into ``apply_chat_template``, which accepts the same
override. This adapter sets both to the stock template with that one raise
replaced by an in-place ``<|im_start|>system`` turn.

Message roles, tool definitions, and tool-result bodies are not rewritten.
``off`` does not read the snapshot.
"""

from __future__ import annotations

import hashlib
import logging
from copy import deepcopy
from pathlib import Path


logger = logging.getLogger("perf_benchmark.plugins.executor.openai_chat.qwen_mid_system")

MODE_OFF = "off"
MODE_RENDER = "render_in_place"
TEMPLATE_ID = "qwen3.5-4b-chat-template-mid-system-render-in-place"
_TRANSFORM = (
    "non-leading system messages stay role=system; an opt-in chat_template "
    "renders them as <|im_start|>system instead of raise_exception. Message, "
    "tool, and tool-result objects are not rewritten."
)
_RAISE = (
    "        {%- if not loop.first %}\n"
    "            {{- raise_exception('System message must be at the beginning.') }}\n"
    "        {%- endif %}"
)
_RENDER = (
    "        {%- if not loop.first %}\n"
    "            {{- '<|im_start|>system\\n' + content + '<|im_end|>\\n' }}\n"
    "        {%- endif %}"
)

_STOCK = Path(__file__).with_name("qwen3_5_4b_chat_template.jinja").read_text(encoding="utf-8")
if _STOCK.count(_RAISE) != 1:
    raise RuntimeError("Qwen3.5-4B chat template no longer contains the mid-system raise")
_PATCHED = _STOCK.replace(_RAISE, _RENDER, 1)
if "System message must be at the beginning." in _PATCHED:
    raise RuntimeError("patched Qwen template still rejects non-leading system messages")
_STOCK_SHA = hashlib.sha256(_STOCK.encode()).hexdigest()
_PATCHED_SHA = hashlib.sha256(_PATCHED.encode()).hexdigest()


def parse_mode(parsed: dict) -> None:
    mode = parsed.get("qwen_mid_system", MODE_OFF)
    if mode not in {MODE_OFF, MODE_RENDER}:
        raise ValueError("qwen_mid_system must be off or render_in_place")
    parsed["qwen_mid_system"] = mode


def stock_template() -> str:
    return _STOCK


def patched_template() -> str:
    return _PATCHED


def apply_to_parameters(parameters: dict, request: dict) -> dict | None:
    """Attach the patched template when a non-leading system message exists.

    Returns an audit record, or None when every system message is already
    first. Mutates ``parameters``. Mutates ``request`` only to add
    ``chat_template`` fields when the snapshot already has one of those keys,
    so the wire object does not contain the key twice. Message and tool
    values are compared to a copy taken before that write.
    """
    messages = request.get("messages")
    if (
        not isinstance(messages, list)
        or not messages
        or not all(isinstance(item, dict) for item in messages)
    ):
        raise ValueError("qwen_mid_system requires a non-empty messages array of objects")
    roles = [_role(message) for message in messages]
    indexes = [index for index, role in enumerate(roles) if role == "system" and index]
    if not indexes:
        return None
    if (
        parameters.get("chat_template") is not None
        or _kwargs(parameters).get("chat_template") is not None
        or _kwargs(request).get("chat_template") is not None
    ):
        raise ValueError("qwen_mid_system refuses to replace an existing chat_template")
    before_messages = deepcopy(messages)
    before_tools = deepcopy(request.get("tools"))
    merged = {**_kwargs(parameters), **_kwargs(request), "chat_template": _PATCHED}
    envelope = "chat_template" in request or "chat_template_kwargs" in request
    if envelope:
        request["chat_template_kwargs"] = merged
        request["chat_template"] = _PATCHED
        parameters.pop("chat_template", None)
        parameters.pop("chat_template_kwargs", None)
        body_rewrite = "envelope_chat_template_only"
    else:
        parameters["chat_template_kwargs"] = merged
        parameters["chat_template"] = _PATCHED
        body_rewrite = "none"
    if messages != before_messages or request.get("tools") != before_tools:
        raise RuntimeError("qwen_mid_system changed messages or tools")
    audit = {
        "strategy": MODE_RENDER,
        "template_id": TEMPLATE_ID,
        "template_sha256": _PATCHED_SHA,
        "stock_template_sha256": _STOCK_SHA,
        "source_roles": roles,
        "sent_roles": list(roles),
        "roles_unchanged": True,
        "messages_unchanged": True,
        "tools_unchanged": True,
        "tool_messages_unchanged": True,
        "mid_system_indexes": indexes,
        "body_rewrite": body_rewrite,
        "transform": _TRANSFORM,
    }
    logger.info(
        "qwen_mid_system strategy=%s template_id=%s template_sha256=%s "
        "mid_system_indexes=%s roles_unchanged=%s messages_unchanged=%s "
        "tools_unchanged=%s body_rewrite=%s",
        audit["strategy"],
        audit["template_id"],
        audit["template_sha256"],
        audit["mid_system_indexes"],
        True,
        True,
        True,
        audit["body_rewrite"],
    )
    return audit


def _kwargs(value: dict) -> dict:
    raw = value.get("chat_template_kwargs")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise TypeError("chat_template_kwargs must be an object")
    return dict(raw)


def _role(message: dict) -> str:
    role = message.get("role")
    if not isinstance(role, str):
        raise TypeError("qwen_mid_system requires string message roles")
    return role


__all__ = [
    "MODE_OFF",
    "MODE_RENDER",
    "TEMPLATE_ID",
    "apply_to_parameters",
    "parse_mode",
    "patched_template",
    "stock_template",
]
