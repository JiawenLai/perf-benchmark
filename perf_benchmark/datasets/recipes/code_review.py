from collections.abc import Mapping

from .spec import MappedRecord
from .support import integer, mapping, optional_text, text


def map_record(row: Mapping[str, object]) -> MappedRecord:
    process = mapping(row.get("process_data"), field="process_data")
    prompts = process.get("prompts")
    if not isinstance(prompts, list) or not prompts:
        raise ValueError("process_data.prompts must not be empty")
    first_prompt = prompts[0]
    if not isinstance(first_prompt, Mapping):
        raise ValueError("process_data.prompts[0] must be an object")
    outputs = mapping(row.get("outputs"), field="outputs")
    usage = outputs.get("usage")
    if not isinstance(usage, Mapping):
        raise ValueError("outputs.usage must be an object")
    return MappedRecord(
        text(first_prompt, "text"),
        optional_text(outputs.get("text")),
        integer(usage.get("prompt_tokens")),
        integer(usage.get("completion_tokens")),
    )
