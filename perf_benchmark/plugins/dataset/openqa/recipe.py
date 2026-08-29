from collections.abc import Mapping

from perf_benchmark.datasets.recipes.spec import MappedDatasetSpec, MappedRecord
from perf_benchmark.datasets.recipes.support import optional_text, text


def _map_record(row: Mapping[str, object]) -> MappedRecord:
    answers = row.get("chatgpt_answers") or row.get("human_answers") or []
    answer = answers[0] if isinstance(answers, list) and answers else None
    return MappedRecord(text(row, "question"), optional_text(answer))


RECIPE = MappedDatasetSpec("openqa", _map_record)
