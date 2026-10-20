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
        plugin="swebench_verified",
        extra=("max_chars",),
    )
    max_chars = parsed.get("max_chars")
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars <= 0:
        raise ValueError("swebench_verified max_chars must be positive")
    return parsed


@register_plugin(
    stage="normalization",
    name="swebench_verified",
    description="Normalize SWE-bench Verified problem statements",
    settings_parser=parse_settings,
)
class SWEBenchVerifiedNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        del source_order
        statement = required_text(record, "problem_statement")
        identifier = required_text(record, "instance_id")
        max_chars = self.settings["max_chars"]
        truncated = len(statement) > max_chars
        prompt = statement[:max_chars]
        metadata: dict[str, Any] = {
            "dataset": "swebench_verified",
            "truncated": truncated,
            "problem_statement_chars": len(statement),
        }
        repo = record.get("repo")
        if repo is not None:
            if not isinstance(repo, str) or not repo:
                raise ValueError("repo must be non-empty text")
            metadata["repo"] = repo
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            None,
            metadata=metadata,
        )


__all__ = ["SWEBenchVerifiedNormalization"]
