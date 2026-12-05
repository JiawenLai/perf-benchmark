"""Decode a gateway's ordered response copy, entirely off the measured path."""

import re

import orjson


_TRACEPARENT = re.compile(r"00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}")
_SOURCE_REASONS = {"empty_text", "missing_text", "tool_call", "non_text", "truncated", "interrupted"}


def _string(value, field, *, optional=False):
    if value is None and optional:
        return None
    if not isinstance(value, str) or not 0 < len(value.encode("utf-8")) <= 512:
        raise ValueError(f"invalid {field}")
    return value


def _chat_stream(raw):
    if not isinstance(raw, str):
        raise ValueError("sse must be text")
    parts, data = [], []
    done = tools = False
    finish = None
    lines = raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines[-1] == "":
        lines.pop()  # A final line terminator alone does not dispatch an SSE event.
    for line in lines:
        if line.startswith("data:"):
            data.append(line[5:].lstrip(" "))
        if line or not data:
            continue
        block = "\n".join(data)
        data.clear()
        if block == "[DONE]":
            if done:
                return "".join(parts), False, "malformed_stream"
            done = True
            continue
        try:
            if done:
                raise ValueError
            event = orjson.loads(block)
            choices = event["choices"]
            if not isinstance(choices, list):
                raise ValueError
            for choice in choices:
                if choice.get("index", 0) != 0:
                    continue
                delta = choice.get("delta", {})
                content = delta.get("content")
                if content is not None:
                    if not isinstance(content, str):
                        raise ValueError
                    parts.append(content)
                tools |= bool(delta.get("tool_calls") or delta.get("function_call"))
                if choice.get("finish_reason") is not None:
                    finish = choice["finish_reason"]
        except (AttributeError, TypeError, KeyError, ValueError):
            return "".join(parts), False, "malformed_stream"
    text = "".join(parts)
    if not done or data or finish is None:
        return text, False, "interrupted"
    if finish in ("length", "content_filter"):
        return text, False, "truncated"
    if finish in ("tool_calls", "function_call") or tools:
        return text, True, "tool_call"
    if finish != "stop":
        return text, False, "interrupted"
    return text, True, None if text.strip() else "empty_text"


def _sequenced_stream(chunks):
    if not isinstance(chunks, list):
        raise ValueError("sse_chunks must be a list")
    ordered = {}
    conflict = None
    for chunk in chunks:
        if not isinstance(chunk, dict) or set(chunk) != {"seq", "data"}:
            raise ValueError("invalid SSE fragment")
        seq, data = chunk["seq"], chunk["data"]
        if type(seq) is not int or seq < 0 or not isinstance(data, str):
            raise ValueError("invalid SSE fragment")
        if seq in ordered and ordered[seq] != data:
            conflict = seq if conflict is None else min(conflict, seq)
        ordered[seq] = data
    prefix = []
    for seq, data in sorted(ordered.items()):
        if seq != len(prefix) or seq == conflict:
            text, _, _ = _chat_stream("".join(prefix))
            return text, False, "malformed_stream" if seq == conflict else "stream_gap"
        prefix.append(data)
    return _chat_stream("".join(prefix))


def decode_mirror(value, run_id):
    if not isinstance(value, dict) or value.get("run_id") != run_id:
        raise ValueError("mirror run_id mismatch")
    if set(value) - {"run_id", "source_request_id", "trial_id", "turn_id", "attempt_no",
                    "traceparent", "text", "sse", "sse_chunks", "protocol", "complete", "reason"}:
        raise ValueError("unknown mirror field")
    identity = {name: _string(value.get(name), name, optional=name != "source_request_id")
                for name in ("source_request_id", "trial_id", "turn_id", "traceparent")}
    attempt = value.get("attempt_no")
    if attempt is not None and (type(attempt) is not int or not 1 <= attempt <= 2**31-1):
        raise ValueError("invalid attempt_no")
    traceparent = identity["traceparent"]
    if traceparent is not None:
        match = _TRACEPARENT.fullmatch(traceparent)
        if not match or int(match[1], 16) == 0 or int(match[2], 16) == 0:
            raise ValueError("invalid traceparent")
    complete = value.get("complete")
    if type(complete) is not bool:
        raise ValueError("complete is required")
    reason = value.get("reason")
    if reason is not None and reason not in _SOURCE_REASONS:
        raise ValueError("invalid mirror reason")
    protocol = _string(value.get("protocol", "final-text"), "protocol")
    if "sse" in value or "sse_chunks" in value:
        if "text" in value or ("sse" in value and "sse_chunks" in value) or protocol != "openai-chat-sse" or reason:
            raise ValueError("sse requires openai-chat-sse protocol")
        text, terminated, reason = (_chat_stream(value["sse"]) if "sse" in value else
                                    _sequenced_stream(value["sse_chunks"]))
        complete = complete and terminated
    else:
        text = value.get("text")
        if text is None and reason in ("missing_text", "non_text", "tool_call", "interrupted"):
            text = ""
        if not isinstance(text, str):
            raise ValueError("text is required")
    if reason in ("truncated", "interrupted", "missing_text"):
        complete = False
    if not complete:
        reason = reason if reason in ("truncated", "malformed_stream", "stream_gap", "missing_text") else "interrupted"
    elif not text.strip() and reason is None:
        reason = "empty_text"
    return {**identity, "run_id": run_id, "attempt_no": attempt, "protocol": protocol,
            "text": text, "complete": complete, "reason": reason}
