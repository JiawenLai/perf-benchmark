from collections.abc import Mapping

from .spec import MappedRecord
from .support import text


def map_record(row: Mapping[str, object]) -> MappedRecord:
    return MappedRecord(text(row, "value"), input_tokens=int(text(row, "key")))
