from collections.abc import Mapping

from .spec import MappedRecord
from .support import boxed_prompt, optional_text, text


def map_record(row: Mapping[str, object]) -> MappedRecord:
    return MappedRecord(boxed_prompt(text(row, "problem")), optional_text(row.get("solution")))
