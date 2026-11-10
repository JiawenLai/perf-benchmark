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

# Hub's only config is named qasper. validation is 281 papers.
_SPLITS = frozenset({"validation", "train", "test"})


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(
        settings,
        plugin="qasper",
        extra=("split", "config", "max_rows", "max_context_chars"),
    )
    config = parsed.get("config", "qasper")
    if config == "default":
        raise ValueError("qasper config must be qasper; Hub has no default config")
    if not isinstance(config, str) or config != "qasper":
        raise ValueError("qasper config must be qasper; Hub has no default config")
    split = parsed.get("split", "validation")
    if not isinstance(split, str) or split not in _SPLITS:
        raise ValueError("qasper split must be validation, train, or test")
    parsed["config"] = config
    parsed["split"] = split
    parsed["max_rows"] = _optional_positive(parsed.get("max_rows"), "qasper max_rows")
    parsed["max_context_chars"] = _required_positive(
        parsed.get("max_context_chars"),
        "qasper max_context_chars",
    )
    return parsed


def _optional_positive(value: object, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _required_positive(value: object, name: str) -> int:
    if value is None:
        raise ValueError(f"{name} is required")
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


@register_plugin(
    stage="normalization",
    name="qasper",
    description="Expand QASPER paper questions with truncated abstract and full text",
    settings_parser=parse_settings,
)
class QasperNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        max_rows = self.settings["max_rows"]
        if max_rows is not None and source_order >= max_rows:
            return
        # One paper expands to one session per qas.question. Answers and evidence
        # stay recorded. The paper text is truncated before the question is appended.
        paper_id = required_text(record, "id")
        document, original, truncated = _document(record, self.settings["max_context_chars"])
        for question, question_id, answers in _questions(record.get("qas")):
            answer, answer_count = _answer(answers)
            prompt = f"{document}\n\nQuestion: {question}"
            identifier = f"qasper/{self.settings['split']}/{paper_id}/{question_id}"
            metadata: dict[str, Any] = {
                "dataset": "qasper",
                "split": self.settings["split"],
                "config": self.settings["config"],
                "license": "cc-by-4.0",
                "paper_id": paper_id,
                "question_id": question_id,
                "truncated": truncated,
                "original_context_chars": original,
                "answer_count": answer_count,
            }
            yield TurnDraft(
                identifier,
                f"{identifier}:turn-1",
                0,
                {"messages": [{"role": "user", "content": prompt}]},
                token_texts(prompt),
                token_texts(answer) if answer is not None else None,
                recorded_response=(
                    {"role": "assistant", "content": answer} if answer is not None else None
                ),
                metadata=metadata,
            )


def _document(record: Mapping[str, Any], limit: int) -> tuple[str, int, bool]:
    title = required_text(record, "title")
    parts = [f"Title: {title}"]
    abstract = optional_text(record, "abstract")
    if abstract is not None:
        parts.append(abstract)
    parts.extend(_sections(record.get("full_text")))
    document = "\n\n".join(parts)
    return document[:limit], len(document), len(document) > limit


def _sections(value: object) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, Mapping):
        raise TypeError("full_text must be an object")
    names = value.get("section_name") or []
    paragraphs = value.get("paragraphs") or []
    if not isinstance(names, list) or not isinstance(paragraphs, list):
        raise TypeError("full_text section_name and paragraphs must be lists")
    if len(names) != len(paragraphs):
        raise ValueError("full_text sections must align")
    blocks = []
    for name, paras in zip(names, paragraphs, strict=True):
        if not isinstance(name, str):
            raise TypeError("full_text section_name entries must be text")
        if not isinstance(paras, list) or not all(isinstance(item, str) for item in paras):
            raise TypeError("full_text paragraphs must be lists of text")
        body = "\n".join(item for item in paras if item)
        if name and body:
            blocks.append(f"{name}\n{body}")
        elif body:
            blocks.append(body)
        elif name:
            blocks.append(name)
    return blocks


def _questions(value: object):
    if isinstance(value, list):
        if not value:
            raise ValueError("qas.question must be non-empty")
        for item in value:
            if not isinstance(item, Mapping):
                raise TypeError("qas entries must be objects")
            yield (
                required_text(item, "question"),
                required_text(item, "question_id"),
                item.get("answers"),
            )
        return
    if not isinstance(value, Mapping):
        raise TypeError("qas must be an object")
    questions = value.get("question")
    identifiers = value.get("question_id")
    answers = value.get("answers")
    if not isinstance(questions, list) or not questions:
        raise ValueError("qas.question must be a non-empty list")
    if not isinstance(identifiers, list) or len(identifiers) != len(questions):
        raise ValueError("qas.question_id must align with qas.question")
    if answers is not None and (not isinstance(answers, list) or len(answers) != len(questions)):
        raise ValueError("qas.answers must align with qas.question")
    for index, question in enumerate(questions):
        if not isinstance(question, str) or not question:
            raise ValueError("qas.question must be non-empty text")
        question_id = identifiers[index]
        if not isinstance(question_id, str) or not question_id:
            raise ValueError("qas.question_id must be non-empty text")
        yield question, question_id, None if answers is None else answers[index]


def _answer(value: object) -> tuple[str | None, int]:
    found = _answer_dicts(value)
    for item in found:
        text = _answer_text(item)
        if text is not None:
            return text, len(found)
    return None, len(found)


def _answer_dicts(value: object) -> list[Mapping[str, Any]]:
    if value is None:
        return []
    if isinstance(value, Mapping) and "answer" in value:
        value = value.get("answer")
    if not isinstance(value, list):
        raise TypeError("qas.answers must be a list")
    found: list[Mapping[str, Any]] = []
    for item in value:
        if isinstance(item, list):
            for nested in item:
                if not isinstance(nested, Mapping):
                    raise TypeError("qas.answers entries must be objects")
                found.append(nested)
            continue
        if not isinstance(item, Mapping):
            raise TypeError("qas.answers entries must be objects")
        if "answer" in item and isinstance(item.get("answer"), list):
            found.extend(_answer_dicts(item))
            continue
        found.append(item)
    return found


def _answer_text(item: Mapping[str, Any]) -> str | None:
    free = item.get("free_form_answer")
    if free is not None and not isinstance(free, str):
        raise TypeError("free_form_answer must be text")
    if isinstance(free, str) and free:
        return free
    spans = item.get("extractive_spans") or []
    if spans:
        if not isinstance(spans, list) or not all(isinstance(span, str) and span for span in spans):
            raise ValueError("extractive_spans must be non-empty text")
        return " ".join(spans)
    yes_no = item.get("yes_no")
    if isinstance(yes_no, bool):
        return "yes" if yes_no else "no"
    if item.get("unanswerable") is True:
        return "unanswerable"
    return None


__all__ = ["QasperNormalization"]
