from collections.abc import Mapping
from typing import Any

from perf_benchmark.pipeline.contracts.normalization import (
    RecordNormalizationPlugin,
    TurnDraft,
    optional_text,
    parse_record_settings,
    required_text,
    token_texts,
)
from perf_benchmark.plugins import register_plugin

# pqa_labeled is 1,000 rows. The other configs are large enough to require a cap.
_CONFIGS = frozenset({"pqa_labeled", "pqa_artificial", "pqa_unlabeled"})
_FULL_OK = "pqa_labeled"


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(
        settings,
        plugin="pubmedqa",
        extra=("split", "config", "max_rows"),
    )
    config = parsed.get("config", _FULL_OK)
    if not isinstance(config, str) or config not in _CONFIGS:
        raise ValueError("pubmedqa config must be pqa_labeled, pqa_artificial, or pqa_unlabeled")
    split = parsed.get("split", "train")
    if not isinstance(split, str) or split != "train":
        raise ValueError("pubmedqa split must be train")
    parsed["config"] = config
    parsed["split"] = split
    parsed["max_rows"] = _optional_positive(parsed.get("max_rows"), "pubmedqa max_rows")
    if config != _FULL_OK and parsed["max_rows"] is None:
        raise ValueError("pubmedqa max_rows is required for pqa_artificial and pqa_unlabeled")
    return parsed


def _optional_positive(value: object, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


@register_plugin(
    stage="normalization",
    name="pubmedqa",
    description="Normalize PubMedQA questions with abstract context and record the long answer",
    settings_parser=parse_settings,
)
class PubMedQANormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        max_rows = self.settings["max_rows"]
        if max_rows is not None and source_order >= max_rows:
            return
        # question plus context.contexts is the only outbound text.
        # long_answer is recorded. final_decision is a short label in metadata.
        question = required_text(record, "question")
        contexts = _contexts(record.get("context"))
        answer = required_text(record, "long_answer")
        prompt = "\n\n".join([*contexts, f"Question: {question}"])
        identifier = f"pubmedqa/{self.settings['config']}/{_pubid(record.get('pubid'))}"
        metadata: dict[str, Any] = {
            "dataset": "pubmedqa",
            "split": self.settings["split"],
            "config": self.settings["config"],
            "license": "mit",
            "context_count": len(contexts),
        }
        decision = optional_text(record, "final_decision")
        if decision is not None:
            metadata["final_decision"] = decision
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            token_texts(answer),
            recorded_response={"role": "assistant", "content": answer},
            metadata=metadata,
        )


def _contexts(value: object) -> list[str]:
    if not isinstance(value, Mapping):
        raise TypeError("context must be an object")
    raw = value.get("contexts")
    if not isinstance(raw, list) or not raw:
        raise ValueError("context.contexts must be a non-empty list")
    contexts = []
    for item in raw:
        if not isinstance(item, str):
            raise TypeError("context.contexts entries must be text")
        if item:
            contexts.append(item)
    if not contexts:
        raise ValueError("context.contexts must include non-empty text")
    return contexts


def _pubid(value: object) -> str:
    if isinstance(value, bool) or isinstance(value, float):
        raise TypeError("pubid must be an integer")
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str) and value.isdigit():
        return value
    raise TypeError("pubid must be an integer")


__all__ = ["PubMedQANormalization"]
