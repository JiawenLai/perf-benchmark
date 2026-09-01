from collections.abc import Mapping
from typing import Any

from tokenizers import Tokenizer

from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins.normalization._support import (
    AdapterNormalization,
    Draft,
    required_text,
    setting_bool,
    tokens,
)


class ShareGPTNormalization(AdapterNormalization):
    def normalize_record(self, record: Mapping[str, Any], source_order: int,
                         tokenizer: Tokenizer | None, settings: Mapping[str, Any]):
        del source_order
        identifier = required_text(record, "id")
        conversation = record.get("conversations")
        if not isinstance(conversation, list) or not conversation or len(conversation) % 2:
            raise ValueError("conversations must contain complete human/gpt pairs")
        pairs = []
        for index in range(0, len(conversation), 2):
            human, assistant = conversation[index:index + 2]
            if not isinstance(human, Mapping) or human.get("from") != "human":
                raise ValueError("conversations must alternate human then gpt")
            if not isinstance(assistant, Mapping) or assistant.get("from") != "gpt":
                raise ValueError("conversations must alternate human then gpt")
            pairs.append((required_text(human, "value"), required_text(assistant, "value")))
        multi_turn = setting_bool(settings, "multi_turn")
        live = setting_bool(settings, "live_continuation")
        if live and not multi_turn:
            raise ValueError("live_continuation requires multi_turn")
        if not multi_turn:
            question, answer = pairs[0]
            yield Draft(identifier, f"{identifier}:turn-1", 0,
                        {"messages": [{"role": "user", "content": question}]},
                        tokens(tokenizer, question), tokens(tokenizer, answer))
            return
        history_tokens = 0
        for ordinal, (question, answer) in enumerate(pairs):
            question_tokens = tokens(tokenizer, question)
            answer_tokens = tokens(tokenizer, answer)
            yield Draft(
                identifier,
                f"{identifier}:turn-{ordinal + 1}",
                ordinal,
                {"role": "user", "content": question},
                history_tokens + question_tokens,
                answer_tokens,
                context_mode="live" if live else "recorded",
                recorded_response=(
                    None if live else {"role": "assistant", "content": answer}
                ),
            )
            history_tokens += question_tokens + answer_tokens


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec("sharegpt", "normalization", ShareGPTNormalization,
                                 "Normalize ShareGPT single or multi-turn conversations"))


__all__ = ["ShareGPTNormalization", "register"]
