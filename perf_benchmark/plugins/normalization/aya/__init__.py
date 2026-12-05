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

# ISO codes on CohereForAI/aya_dataset. demographics is not a language config.
LANGUAGE_CODES = frozenset({
    "acq", "amh", "apc", "arb", "ars", "ary", "arz", "ben", "ceb", "dan", "deu", "ell",
    "eng", "eus", "fil", "fin", "fra", "gle", "guj", "hat", "hau", "hin", "hun", "ibo",
    "ind", "ita", "jav", "jpn", "kan", "kir", "kor", "kur", "lit", "mal", "mar", "mlg",
    "msa", "mya", "nep", "nld", "nso", "nya", "pan", "pes", "pol", "por", "pus", "rus",
    "sin", "sna", "snd", "som", "spa", "sqi", "srp", "sun", "swa", "swe", "tam", "tel",
    "tha", "tur", "ukr", "urd", "vie", "wol", "xho", "yor", "zho", "zul",
})


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(
        settings,
        plugin="aya",
        extra=("split", "config", "language", "language_code", "max_rows"),
    )
    config = parsed.get("config", "default")
    if config == "demographics":
        raise ValueError("aya demographics config is out of scope")
    if not isinstance(config, str) or config != "default":
        raise ValueError("aya config must be default")
    split = parsed.get("split", "test")
    if not isinstance(split, str) or split not in {"test", "train"}:
        raise ValueError("aya split must be test or train")
    language_code = parsed.get("language_code", "zho")
    if not isinstance(language_code, str) or language_code not in LANGUAGE_CODES:
        raise ValueError("aya language_code must be an Aya ISO code")
    language = parsed.get("language")
    if language is not None and (not isinstance(language, str) or not language):
        raise ValueError("aya language must be non-empty text")
    parsed["config"] = config
    parsed["split"] = split
    parsed["language_code"] = language_code
    parsed["language"] = language
    parsed["max_rows"] = _optional_positive(parsed.get("max_rows"), "aya max_rows")
    if split == "train" and parsed["max_rows"] is None:
        raise ValueError("aya train requires max_rows")
    return parsed


def _optional_positive(value: object, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


@register_plugin(
    stage="normalization",
    name="aya",
    description="Normalize Aya Dataset instructions to one user message and record the target",
    settings_parser=parse_settings,
)
class AyaNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        max_rows = self.settings["max_rows"]
        if max_rows is not None and source_order >= max_rows:
            return
        # inputs is the only outbound text. targets stay recorded.
        prompt = required_text(record, "inputs")
        target = required_text(record, "targets")
        language_code = required_text(record, "language_code")
        language = required_text(record, "language")
        if language_code != self.settings["language_code"]:
            return
        wanted = self.settings["language"]
        if wanted is not None and language != wanted:
            return
        identifier = f"aya/{self.settings['split']}/{language_code}/{source_order}"
        metadata: dict[str, Any] = {
            "dataset": "aya",
            "split": self.settings["split"],
            "config": self.settings["config"],
            "language": language,
            "language_code": language_code,
            "license": "apache-2.0",
        }
        annotation = record.get("annotation_type")
        if annotation is not None and annotation != "":
            if not isinstance(annotation, str):
                raise TypeError("annotation_type must be text")
            metadata["annotation_type"] = annotation
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            token_texts(target),
            recorded_response={"role": "assistant", "content": target},
            metadata=metadata,
        )


__all__ = ["LANGUAGE_CODES", "AyaNormalization"]
