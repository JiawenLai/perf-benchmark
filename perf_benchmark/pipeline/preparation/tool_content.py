"""Rewrite dataset tool calls into plain text once, while a payload is prepared."""

import copy
from dataclasses import replace

from perf_benchmark.pipeline.contracts.normalization import (
    RecordNormalizationError,
    TokenTexts,
    compact_json_text,
    message_profile,
    resolve_token,
    token_plan,
    token_texts,
)

# Schemas are dropped, not copied into the prompt.
DROPPED_FIELDS = ("tools", "tool_choice", "parallel_tool_calls")

conversions = 0


def dataset_mode(config):
    dataset = config.get("dataset", {}) if isinstance(config, dict) else {}
    if not isinstance(dataset, dict):
        raise TypeError("dataset must be an object")
    unknown = sorted(set(dataset) - {"tool_content"})
    if unknown:
        raise ValueError("unknown dataset settings: " + ", ".join(unknown))
    mode = dataset.get("tool_content", "send")
    if mode not in {"send", "text"}:
        raise ValueError("dataset.tool_content must be send or text")
    return mode


def parse_dataset_config(config):
    mode = dataset_mode(config)
    if mode != "text":
        return config, mode
    config = copy.deepcopy(config)
    pipeline = config.get("pipeline")
    executor = pipeline.get("executor") if isinstance(pipeline, dict) else None
    settings = executor.get("settings") if isinstance(executor, dict) else None
    extra = settings.get("extra_body") if isinstance(settings, dict) else None
    if isinstance(extra, dict):
        settings["extra_body"] = strip_dataset_tool_fields(extra)
    return config, mode


def strip_dataset_tool_fields(value):
    if not isinstance(value, dict):
        raise TypeError("request fields must be an object")
    return {key: item for key, item in value.items() if key not in DROPPED_FIELDS}


def convert_request(request):
    global conversions
    conversions += 1
    if not isinstance(request, dict):
        raise TypeError("tool content request must be an object")
    if "messages" in request:
        return _with_messages(request, "messages", _convert_messages(request.get("messages")))
    if "input" in request:
        return _convert_responses(request)
    if "role" in request:
        messages, calls, results = _convert_messages([request])
        if len(messages) != 1:
            raise ValueError("a single message converted into multiple messages")
        return messages[0], calls, results
    dropped = strip_dataset_tool_fields(request)
    return (request if dropped == request else dropped), 0, 0


def apply_draft(draft):
    request = draft.request
    if not isinstance(request, dict):
        return draft, None, 0, 0
    converted, calls, results = convert_request(request)
    recorded, recorded_calls, recorded_results = draft.recorded_response, 0, 0
    if isinstance(recorded, dict) and (
        "messages" in recorded or "input" in recorded or "role" in recorded
        or any(key in recorded for key in DROPPED_FIELDS)
    ):
        recorded, recorded_calls, recorded_results = convert_request(recorded)
    calls += recorded_calls
    results += recorded_results
    if converted == request and recorded == draft.recorded_response:
        return draft, None, 0, 0
    messages = converted.get("messages") if isinstance(converted, dict) else None
    profile, system_tokens, developer_tokens = draft.profile, draft.system_tokens, draft.developer_tokens
    if isinstance(messages, list):
        profile, system_tokens, developer_tokens = message_profile(messages)
        fingerprint = None if draft.profile is None else draft.profile.tokenizer_fingerprint
        extra = {"tokenizer_fingerprint": fingerprint} if fingerprint else {}
        profile = replace(profile, tool_count=0, **extra)
    elif profile is not None:
        profile = replace(profile, tool_count=0)
    updated = replace(
        draft, request=converted, recorded_response=recorded, profile=profile,
        estimated_input_tokens=token_texts(compact_json_text(converted)),
        system_tokens=system_tokens, developer_tokens=developer_tokens,
        metadata={**draft.metadata, "tool_content": "text", "converted_tool_calls": calls,
                  "converted_tool_results": results},
    )
    return updated, draft.estimated_input_tokens, calls, results


def convert_drafts(drafts, stats):
    converted, plans = [], []
    for draft in drafts:
        try:
            updated, plan, calls, results = apply_draft(draft)
        except ValueError as exc:
            order = getattr(draft, "source_order", None)
            if order is None:
                raise
            raise RecordNormalizationError(order, exc) from exc
        converted.append(updated)
        plans.append(plan)
        if stats is not None:
            stats["converted_tool_calls"] += calls
            stats["converted_tool_results"] += results
    return converted, plans


def record_length_deltas(resolved, send_plans, tokenizer, stats):
    pending = [plan for plan in send_plans if plan is not None]
    lengths = iter(_token_lengths(pending, tokenizer))
    output = []
    for draft, plan in zip(resolved, send_plans, strict=True):
        text_length = draft.estimated_input_tokens
        send_length = next(lengths) if plan is not None else text_length
        if plan is not None:
            draft = replace(draft, metadata={
                **draft.metadata, "tool_content_send_input_tokens": send_length,
                "tool_content_text_input_tokens": text_length,
                "tool_content_input_token_delta": send_length - text_length,
            })
        if stats is not None:
            stats["send_input_tokens"] += send_length
            stats["text_input_tokens"] += text_length
        output.append(draft)
    return output


def _token_lengths(plans, tokenizer):
    prepared, texts = [], []
    for plan in plans:
        value = token_plan(plan, "estimated_input_tokens")
        prepared.append(value)
        if isinstance(value, TokenTexts):
            texts.extend(value.texts)
    counts = iter(tokenizer.tokenizer.count_batch(texts) if texts else ())
    return [value if isinstance(value, int) else resolve_token(value, counts) for value in prepared]


def _with_messages(request, key, converted):
    messages, calls, results = converted
    if not any(name in request for name in DROPPED_FIELDS) and messages is request.get(key):
        return request, 0, 0
    payload = strip_dataset_tool_fields(request)
    payload[key] = messages
    return payload, calls, results


def _convert_responses(request):
    value = request.get("input")
    if isinstance(value, str):
        payload = strip_dataset_tool_fields(request)
        return (request if payload == request else payload), 0, 0
    if not isinstance(value, list):
        raise ValueError("Responses input must be text or a list")
    names, items = {}, []
    calls = results = 0
    changed = any(key in request for key in DROPPED_FIELDS)
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("Responses input items must be objects")
        kind = item.get("type", "message")
        if kind == "function_call":
            items.append({"type": "message", "role": "assistant", "content": _format_call(item, names)})
            calls, changed = calls + 1, True
        elif kind == "function_call_output":
            produced = _format_result({"tool_call_id": item.get("call_id", item.get("id")),
                                       "content": item.get("output")}, names)
            items.append({"type": "message", **produced})
            results, changed = results + 1, True
        elif kind == "message":
            items.append(item)
        else:
            raise ValueError(f"unsupported Responses input type: {kind}")
    if not changed:
        return request, 0, 0
    return _with_messages(request, "input", (_merge_same_role(items), calls, results))


def _convert_messages(messages):
    if not isinstance(messages, list):
        raise ValueError("messages must be a list")
    names, converted = {}, []
    calls = results = 0
    changed = False
    for message in messages:
        if not isinstance(message, dict):
            raise ValueError("messages must be objects")
        tool_calls = message.get("tool_calls")
        if "tool_calls" in message and not tool_calls:
            converted.append({key: value for key, value in message.items() if key != "tool_calls"})
            changed = True
            continue
        if tool_calls:
            if message.get("role") != "assistant":
                raise ValueError("tool_calls require role assistant")
            if not isinstance(tool_calls, list):
                raise ValueError("tool_calls must be a list")
            blocks = [_format_call(call, names) for call in tool_calls]
            calls += len(blocks)
            base = _text_content(message.get("content"))
            addition = "\n\n".join(blocks)
            kept = {key: value for key, value in message.items() if key not in {"tool_calls", "content"}}
            kept["content"] = addition if not base else base + "\n" + addition
            converted.append(kept)
            changed = True
            continue
        if message.get("role") == "tool":
            converted.append(_format_result(message, names))
            results += 1
            changed = True
            continue
        converted.append(message)
    if not changed:
        return messages, 0, 0
    return _merge_same_role(converted), calls, results


def _format_call(call, names):
    if not isinstance(call, dict):
        raise ValueError("tool_call must be an object")
    identifier = _required(call.get("call_id", call.get("id")), "tool_call requires id")
    name = _required(_function_field(call, "name") or call.get("name"), "tool_call requires name")
    arguments = _function_field(call, "arguments")
    if arguments is None:
        arguments = call.get("arguments")
    if not isinstance(arguments, str):
        raise ValueError("tool_call requires arguments string")
    names.setdefault(identifier, name)
    return f"[tool_call id={identifier} name={name}]\n{arguments}"


def _format_result(message, names):
    identifier = _required(message.get("tool_call_id"), "tool result requires tool_call_id")
    name = names.get(identifier)
    header = f"[tool_result id={identifier} name={name}]" if name else f"[tool_result id={identifier}]"
    kept = {key: value for key, value in message.items() if key not in {"role", "content", "tool_call_id", "name"}}
    kept["role"] = "user"
    kept["content"] = header + "\n" + _text_content(message.get("content"))
    return kept


def _merge_same_role(messages):
    merged = []
    for message in messages:
        role = message.get("role")
        previous = merged[-1] if merged else None
        same = previous is not None and role is not None and previous.get("role") == role
        if same and previous.get("type", "message") == message.get("type", "message"):
            previous["content"] = _text_content(previous.get("content")) + "\n\n" + _text_content(message.get("content"))
            continue
        merged.append(dict(message))
    return merged


def _text_content(content):
    if content is None or isinstance(content, str):
        return "" if not isinstance(content, str) else content
    if not isinstance(content, list):
        raise ValueError("message content must be text or a parts array")
    parts = []
    for part in content:
        text = part if isinstance(part, str) else part.get("text") if isinstance(part, dict) else None
        if not isinstance(text, str):
            raise ValueError("message content parts must be text")
        parts.append(text)
    return "".join(parts)


def _required(value, message):
    if not isinstance(value, str) or not value:
        raise ValueError(message)
    return value


def _function_field(call, name):
    function = call.get("function")
    value = function.get(name) if isinstance(function, dict) else None
    return value if isinstance(value, str) and (name == "arguments" or value) else None
