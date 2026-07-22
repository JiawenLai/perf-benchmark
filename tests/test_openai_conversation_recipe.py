from __future__ import annotations

from perf_benchmark.datasets.recipes.conversation import ConversationTurnReader
from perf_benchmark.datasets.io.readers import RawRecord


class Rows:
    name = "rows"
    version = "1"

    def read(self, _source):
        yield RawRecord(
            {
                "id": "conversation-1",
                "messages": [
                    {"role": "user", "content": "first"},
                    {"role": "assistant", "content": "recorded-1"},
                    {"role": "user", "content": "second"},
                    {"role": "assistant", "content": "recorded-2"},
                ],
            },
            "fixture:1",
        )


def test_openai_conversation_rows_expand_incrementally_for_actual_context() -> None:
    rows = list(
        ConversationTurnReader(
            Rows(),
            recipe="openai-conversation",
            context_mode="append-actual",
        ).read("unused")
    )

    assert [row.value["messages"] for row in rows] == [
        [{"role": "user", "content": "first"}],
        [{"role": "user", "content": "second"}],
    ]
    assert [row.value["answer"] for row in rows] == ["recorded-1", "recorded-2"]
    assert [row.value["sequence"] for row in rows] == [0, 1]
