import hashlib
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

# Statement examples are truncated. Later examples stay out of the user message.
_MAX_EXAMPLES = 2


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(
        settings,
        plugin="codeforces",
        extra=(
            "split",
            "config",
            "max_rows",
            "max_description_chars",
            "include_io",
            "max_io_chars",
        ),
    )
    split = parsed.get("split", "test")
    if not isinstance(split, str) or split not in {"test", "train"}:
        raise ValueError("codeforces split must be test or train")
    config = parsed.get("config", "default")
    if not isinstance(config, str) or config != "default":
        raise ValueError("codeforces config must be default; verifiable configs are out of scope")
    include_io = parsed.get("include_io", True)
    if not isinstance(include_io, bool):
        raise ValueError("codeforces include_io must be a boolean")
    parsed["split"] = split
    parsed["config"] = config
    parsed["include_io"] = include_io
    parsed["max_rows"] = _optional_positive(parsed.get("max_rows"), "codeforces max_rows")
    parsed["max_description_chars"] = _positive(
        parsed.get("max_description_chars"), "codeforces max_description_chars",
    )
    parsed["max_io_chars"] = _positive(
        parsed.get("max_io_chars", 2000), "codeforces max_io_chars",
    )
    if split == "train" and parsed["max_rows"] is None:
        raise ValueError("codeforces train requires max_rows")
    return parsed


def _optional_positive(value: object, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _positive(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


@register_plugin(
    stage="normalization",
    name="codeforces",
    description="Normalize Codeforces statements to one user message without executing tests",
    settings_parser=parse_settings,
)
class CodeforcesNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        max_rows = self.settings["max_rows"]
        if max_rows is not None and source_order >= max_rows:
            return
        title = required_text(record, "title")
        description = required_text(record, "description")
        # Length filter drops long statements. It does not run tests.
        if len(description) > self.settings["max_description_chars"]:
            return
        prompt = _prompt(title, description, record, self.settings)
        editorial = _editorial(record.get("editorial"))
        identifier = f"codeforces/{self.settings['split']}/{_problem_id(record, title, description)}"
        metadata: dict[str, Any] = {
            "dataset": "codeforces",
            "split": self.settings["split"],
            "config": self.settings["config"],
            "license": "cc-by-4.0",
        }
        metadata.update(_statement_metadata(record))
        # Counts only. official_tests, generated_tests bodies, generated_checker,
        # and executable are never run on the load/normalize path.
        metadata.update(_ignored_test_metadata(record))
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            token_texts(editorial) if editorial is not None else None,
            recorded_response=(
                {"role": "assistant", "content": editorial} if editorial is not None else None
            ),
            metadata=metadata,
        )


def _prompt(title: str, description: str, record: Mapping[str, Any], settings: Mapping[str, Any]) -> str:
    parts = [title, "", description]
    if not settings["include_io"]:
        return "\n".join(parts)
    limit = settings["max_io_chars"]
    input_format = _optional_section(record, "input_format", limit)
    output_format = _optional_section(record, "output_format", limit)
    examples = _examples(record.get("examples"), limit)
    if input_format is not None:
        parts.extend(["", "Input", input_format])
    if output_format is not None:
        parts.extend(["", "Output", output_format])
    if examples is not None:
        parts.extend(["", examples])
    return "\n".join(parts)


def _optional_section(record: Mapping[str, Any], name: str, limit: int) -> str | None:
    value = record.get(name)
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise TypeError(f"{name} must be text")
    return _truncate(value, limit)


def _examples(value: object, limit: int) -> str | None:
    if value is None or value == []:
        return None
    if not isinstance(value, list):
        raise TypeError("examples must be a list")
    blocks = []
    for index, item in enumerate(value[:_MAX_EXAMPLES], start=1):
        if not isinstance(item, Mapping):
            raise TypeError("examples entries must be objects")
        sample_input = item.get("input", "")
        sample_output = item.get("output", "")
        if not isinstance(sample_input, str) or not isinstance(sample_output, str):
            raise TypeError("examples input and output must be text")
        blocks.append(
            f"Example {index}\nInput:\n{_truncate(sample_input, limit)}\n"
            f"Output:\n{_truncate(sample_output, limit)}"
        )
    if not blocks:
        return None
    return "\n\n".join(blocks)


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n[truncated]"


def _editorial(value: object) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise TypeError("editorial must be text")
    return value


def _problem_id(record: Mapping[str, Any], title: str, description: str) -> str:
    value = record.get("id")
    if value is None or value == "":
        return hashlib.sha256(f"{title}\n{description}".encode()).hexdigest()
    if not isinstance(value, str):
        raise TypeError("id must be text")
    return value


def _statement_metadata(record: Mapping[str, Any]) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    contest_id = record.get("contest_id")
    if contest_id is not None and contest_id != "":
        if not isinstance(contest_id, str):
            raise TypeError("contest_id must be text")
        metadata["contest_id"] = contest_id
    rating = record.get("rating")
    if rating is not None:
        if isinstance(rating, bool) or not isinstance(rating, int):
            raise TypeError("rating must be an integer")
        metadata["rating"] = rating
    tags = record.get("tags")
    if tags is not None:
        if not isinstance(tags, list) or not all(isinstance(tag, str) and tag for tag in tags):
            raise TypeError("tags must be a list of non-empty text")
        metadata["tags"] = list(tags)
    return metadata


def _ignored_test_metadata(record: Mapping[str, Any]) -> dict[str, Any]:
    """Record that test columns existed. Do not copy or run their payloads."""
    metadata: dict[str, Any] = {}
    official = record.get("official_tests")
    if official is not None:
        if not isinstance(official, list):
            raise TypeError("official_tests must be a list")
        metadata["official_tests_count"] = len(official)
    generated = record.get("generated_tests")
    if generated is not None:
        if isinstance(generated, bool) or not isinstance(generated, int) or generated < 0:
            raise TypeError("generated_tests must be a non-negative integer")
        metadata["generated_tests"] = generated
    executable = record.get("executable")
    if executable is not None:
        if not isinstance(executable, bool):
            raise TypeError("executable must be boolean")
        metadata["executable"] = executable
    checker = record.get("generated_checker")
    if checker is not None and checker != "":
        if not isinstance(checker, str):
            raise TypeError("generated_checker must be text")
        metadata["generated_checker_present"] = True
    return metadata


__all__ = ["CodeforcesNormalization"]
