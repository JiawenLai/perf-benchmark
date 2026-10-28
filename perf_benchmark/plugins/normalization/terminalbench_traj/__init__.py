import json
import logging
import math
from collections.abc import Mapping
from typing import Any

from perf_benchmark.pipeline.contracts.normalization import (
    RecordNormalizationPlugin,
    TurnDraft,
    parse_record_settings,
    required_text,
    token_texts,
)
from perf_benchmark.plugins import register_plugin

logger = logging.getLogger(__name__)
_SRC_ROLES = {"user": "user", "agent": "assistant", "system": "system"}


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(settings, plugin="terminalbench_traj", extra=("max_isl",))
    parsed["max_isl"] = _positive(parsed.get("max_isl"), "max_isl")
    return parsed


def _positive(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"terminalbench_traj {name} must be a positive integer")
    return value


@register_plugin(
    stage="normalization",
    name="terminalbench_traj",
    description="Normalize Terminal-Bench text trajectories without emitting Chat tools",
    settings_parser=parse_settings,
)
class TerminalBenchTrajNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        if "steps" not in record:
            raise ValueError("steps is required")
        identifier = required_text(record, "trial_id")
        task_name = required_text(record, "task_name")
        agent = required_text(record, "agent")
        model = required_text(record, "model")
        reward = _reward(record.get("reward"))
        declared = _whole_number(record.get("input_tokens"), "input_tokens")
        output_tokens = _whole_number(record.get("output_tokens"), "output_tokens")
        if declared is not None and declared > self.settings["max_isl"]:
            logger.warning(
                "terminalbench_traj: skipped source_order=%s trial_id=%s reason=max_isl "
                "isl=%s limit=%s source=input_tokens",
                source_order,
                identifier,
                declared,
                self.settings["max_isl"],
            )
            return
        steps = _steps(record.get("steps"))
        if steps is None:
            logger.info(
                "terminalbench_traj: skipped source_order=%s trial_id=%s reason=empty_steps",
                source_order,
                identifier,
            )
            return
        messages = _messages(steps)
        parts = [message["content"] for message in messages if message["content"]]
        if declared is None:
            estimate, source = _estimate(parts), "estimate"
        else:
            estimate, source = declared, "input_tokens"
        if estimate > self.settings["max_isl"]:
            logger.warning(
                "terminalbench_traj: skipped source_order=%s trial_id=%s reason=max_isl "
                "isl=%s limit=%s source=%s",
                source_order,
                identifier,
                estimate,
                self.settings["max_isl"],
                source,
            )
            return
        if declared is None:
            record.pop("input_tokens", None)
        else:
            record["input_tokens"] = declared
        if output_tokens is None:
            record.pop("output_tokens", None)
        else:
            record["output_tokens"] = output_tokens
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": messages},
            token_texts(*parts),
            None,
            metadata={
                "dataset": "terminalbench_traj",
                "task_name": task_name,
                "agent": agent,
                "model": model,
                "reward": reward,
                "isl_estimate": estimate,
                "isl_source": source,
            },
        )


def _reward(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("reward must be an integer or null")
    return value


def _whole_number(value: object, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise TypeError(f"{name} must be a whole number or null")
    if isinstance(value, float):
        if not math.isfinite(value) or value < 0 or value != math.trunc(value):
            raise ValueError(f"{name} must be a whole number or null")
        return int(value)
    if isinstance(value, int) and value >= 0:
        return value
    raise ValueError(f"{name} must be a whole number or null")


def _steps(value: object) -> list[Any] | None:
    if isinstance(value, str):
        if not value.strip():
            return None
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError("steps must be a JSON list") from exc
    if value is None or value == []:
        return None
    if not isinstance(value, list):
        raise TypeError("steps must be a list")
    return value


def _messages(steps: list[Any]) -> list[dict[str, str]]:
    messages: list[dict[str, str]] = []
    for step in steps:
        if not isinstance(step, Mapping):
            raise TypeError("steps must be objects")
        src = step.get("src")
        if src not in _SRC_ROLES:
            raise ValueError(f"unsupported step src: {src!r}")
        msg = step.get("msg")
        if msg is None:
            msg = ""
        if not isinstance(msg, str):
            raise TypeError("step msg must be text")
        tools = step.get("tools")
        if tools is None:
            tools = []
        if not isinstance(tools, list):
            raise TypeError("step tools must be a list")
        blocks = []
        if msg:
            blocks.append(msg)
        if tools:
            blocks.append(_tool_text(tools))
        content = "\n\n".join(blocks)
        obs = step.get("obs")
        if obs is not None and not isinstance(obs, str):
            raise TypeError("step obs must be text")
        if not content and not obs:
            raise ValueError("step has no text")
        if content:
            _append(messages, _SRC_ROLES[src], content)
        if obs:
            _append(messages, "user", f"[obs]\n{obs}")
    if not messages or not any(message["role"] == "user" for message in messages):
        raise ValueError("steps must include a user or observation message")
    return messages


def _append(messages: list[dict[str, str]], role: str, content: str) -> None:
    if messages and messages[-1]["role"] == role:
        messages[-1]["content"] = f"{messages[-1]['content']}\n\n{content}"
        return
    messages.append({"role": role, "content": content})


def _tool_text(tools: list[Any]) -> str:
    blocks = []
    for tool in tools:
        if not isinstance(tool, Mapping):
            raise TypeError("step tools must be objects")
        blocks.append(
            f"[tool fn={required_text(tool, 'fn')}]\n{_cmd_text(tool.get('cmd', ''))}".rstrip()
        )
    return "\n\n".join(blocks)


def _cmd_text(cmd: object) -> str:
    if cmd is None:
        return ""
    if isinstance(cmd, str):
        return cmd
    if isinstance(cmd, list) and all(isinstance(item, str) for item in cmd):
        return " ".join(cmd)
    if isinstance(cmd, (list, dict)) or (
        isinstance(cmd, (int, float)) and not isinstance(cmd, bool)
    ):
        if isinstance(cmd, float) and not math.isfinite(cmd):
            raise TypeError("step tool cmd must be text or JSON")
        return json.dumps(cmd, ensure_ascii=False, separators=(",", ":"))
    raise TypeError("step tool cmd must be text or JSON")


def _estimate(parts: list[str]) -> int:
    return sum((len(part) + 3) // 4 for part in parts)


__all__ = ["TerminalBenchTrajNormalization"]
