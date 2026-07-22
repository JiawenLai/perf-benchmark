from collections.abc import Mapping

from .spec import MappedRecord
from .support import optional_text


def map_record(row: Mapping[str, object]) -> MappedRecord:
    prompt = row.get("prompt") or row.get("text")
    if not isinstance(prompt, str) or not prompt:
        raise ValueError("missing prompt or text")
    return MappedRecord(prompt, optional_text(row.get("code")))
