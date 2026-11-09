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


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(
        settings,
        plugin="opencode_instruct",
        extra=("split", "config", "max_rows", "domain"),
    )
    config = parsed.get("config", "train")
    if not isinstance(config, str) or config != "train":
        raise ValueError("opencode_instruct config must be train; Hub has no default config")
    split = parsed.get("split", "train")
    if not isinstance(split, str) or split != "train":
        raise ValueError("opencode_instruct split must be train")
    domain = parsed.get("domain")
    if not isinstance(domain, str) or not domain:
        raise ValueError("opencode_instruct domain is required")
    parsed["config"] = config
    parsed["split"] = split
    parsed["domain"] = domain
    parsed["max_rows"] = _required_positive(parsed.get("max_rows"), "opencode_instruct max_rows")
    return parsed


def _required_positive(value: object, name: str) -> int:
    if value is None:
        raise ValueError(f"{name} is required")
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


@register_plugin(
    stage="normalization",
    name="opencode_instruct",
    description="Normalize OpenCodeInstruct inputs to one user message without executing unit tests",
    settings_parser=parse_settings,
)
class OpenCodeInstructNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        max_rows = self.settings["max_rows"]
        if source_order >= max_rows:
            return
        # input is the only outbound text. output is recorded. unit_tests are
        # not executed and their bodies are not copied into the request or metadata.
        prompt = required_text(record, "input")
        output = required_text(record, "output")
        domain = required_text(record, "domain")
        if domain != self.settings["domain"]:
            return
        identifier = required_text(record, "id")
        session_id = f"opencode_instruct/{self.settings['split']}/{identifier}"
        metadata: dict[str, Any] = {
            "dataset": "opencode_instruct",
            "split": self.settings["split"],
            "config": self.settings["config"],
            "domain": domain,
            "license": "cc-by-4.0",
        }
        if _held(record.get("unit_tests"), "unit_tests"):
            metadata["unit_tests_present"] = True
        if _held(record.get("tests_execution_status"), "tests_execution_status"):
            metadata["tests_execution_status_present"] = True
        if _held(record.get("llm_judgement"), "llm_judgement"):
            metadata["llm_judgement_present"] = True
        _remember_text(metadata, record, "generation_algorithm")
        _remember_text(metadata, record, "average_test_score")
        yield TurnDraft(
            session_id,
            f"{session_id}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            token_texts(output),
            recorded_response={"role": "assistant", "content": output},
            metadata=metadata,
        )


def _held(value: object, name: str) -> bool:
    """True when a code or judgement column has a body. The body is not copied."""
    if value is None or value == "" or value == []:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return True
    raise TypeError(f"{name} must be text")


def _remember_text(metadata: dict[str, Any], record: Mapping[str, Any], name: str) -> None:
    value = record.get(name)
    if value is None or value == "":
        return
    if not isinstance(value, str):
        raise TypeError(f"{name} must be text")
    metadata[name] = value


__all__ = ["OpenCodeInstructNormalization"]
