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

# Hub configs on CohereLabs/Global-MMLU. The loader config name is this code.
LANGUAGES = frozenset({
    "am", "ar", "bn", "cs", "de", "el", "en", "es", "fa", "fil", "fr", "ha", "he", "hi",
    "id", "ig", "it", "ja", "ko", "ky", "lt", "mg", "ms", "ne", "nl", "ny", "pl", "pt",
    "ro", "ru", "si", "sn", "so", "sr", "sv", "sw", "te", "tr", "uk", "vi", "yo", "zh",
})
_SPLITS = frozenset({"dev", "test"})
_OPTIONS = ("option_a", "option_b", "option_c", "option_d")
_LETTERS = ("A", "B", "C", "D")
_TEXT_META = (
    "subject",
    "subject_category",
    "required_knowledge",
    "time_sensitive",
    "reference",
    "culture",
    "region",
    "country",
    "cultural_sensitivity_label",
)


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(
        settings, plugin="global_mmlu", extra=("language", "split"),
    )
    language = parsed.get("language", "zh")
    split = parsed.get("split", "test")
    if not isinstance(language, str) or language not in LANGUAGES:
        raise ValueError("global_mmlu language must be a Global-MMLU config code")
    if not isinstance(split, str) or split not in _SPLITS:
        raise ValueError("global_mmlu split must be test or dev")
    parsed["language"] = language
    parsed["split"] = split
    return parsed


@register_plugin(
    stage="normalization",
    name="global_mmlu",
    description="Normalize Global-MMLU questions and four options to one user message",
    settings_parser=parse_settings,
)
class GlobalMMLUNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        del source_order
        question = required_text(record, "question")
        options = [required_text(record, name) for name in _OPTIONS]
        answer = required_text(record, "answer")
        if answer not in _LETTERS:
            raise ValueError("answer must be A, B, C, or D")
        sample_id = required_text(record, "sample_id")
        lines = "\n".join(
            f"{letter}. {option}" for letter, option in zip(_LETTERS, options, strict=True)
        )
        prompt = f"{question}\n{lines}\nAnswer with the letter only."
        metadata: dict[str, Any] = {
            "dataset": "global_mmlu",
            "language": self.settings["language"],
            "split": self.settings["split"],
        }
        for name in _TEXT_META:
            value = record.get(name)
            if value is None:
                continue
            if not isinstance(value, str):
                raise TypeError(f"{name} must be text")
            metadata[name] = value
        annotated = record.get("is_annotated")
        if annotated is not None:
            if not isinstance(annotated, bool):
                raise TypeError("is_annotated must be boolean")
            metadata["is_annotated"] = annotated
        yield TurnDraft(
            sample_id,
            f"{sample_id}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            token_texts(answer),
            metadata=metadata,
        )


__all__ = ["LANGUAGES", "GlobalMMLUNormalization"]
