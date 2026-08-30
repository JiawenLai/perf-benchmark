from __future__ import annotations

import logging
from pathlib import Path

from tokenizers import Tokenizer

from perf_benchmark.core.lifecycle import (
    SELECTOR_COMPLETED,
    SELECTOR_SAMPLE_ACCEPTED,
    SELECTOR_SAMPLE_REJECTED,
)
from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry

logger = logging.getLogger("perf_benchmark.selector.token_length")


class TokenLengthSelector:
    REQUIRED = ("tokenizer_path", "input_tokens_gt", "output_tokens_lt", "limit")

    async def select(self, run: Run, ctx: StageContext) -> Run:
        missing = [name for name in self.REQUIRED if name not in ctx.settings]
        if missing:
            raise ValueError(f"missing selector settings: {', '.join(missing)}")
        path = Path(str(ctx.settings["tokenizer_path"])).expanduser()
        if not path.is_absolute():
            path = ctx.base_dir / path
        if path.name != "tokenizer.json" or not path.is_file():
            raise ValueError(f"tokenizer.json does not exist: {path}")
        input_gt = int(ctx.settings["input_tokens_gt"])
        output_lt = int(ctx.settings["output_tokens_lt"])
        limit = int(ctx.settings["limit"])
        if input_gt < 0 or output_lt <= 0 or limit <= 0:
            raise ValueError("token thresholds and limit must be positive")
        logger.info(
            "token selection started run_id=%s tokenizer=%s input_gt=%d output_lt=%d limit=%d",
            run.id,
            path,
            input_gt,
            output_lt,
            limit,
        )
        tokenizer = Tokenizer.from_file(str(path))
        selected: list[tuple[Trial, Session]] = []
        candidates = 0
        qualified = 0
        for trial in run.trials:
            for session in trial.sessions:
                candidates += 1
                turn = self._single_turn(session)
                input_tokens = len(
                    tokenizer.encode(self._input_text(turn), add_special_tokens=False).ids
                )
                output_tokens = len(
                    tokenizer.encode(self._reference_output(turn), add_special_tokens=False).ids
                )
                turn.metadata["input_tokens"] = input_tokens
                turn.metadata["reference_output_tokens"] = output_tokens
                logger.debug(
                    "token candidate run_id=%s session_id=%s input_tokens=%d output_tokens=%d",
                    run.id,
                    session.id,
                    input_tokens,
                    output_tokens,
                )
                if input_tokens > input_gt and output_tokens < output_lt:
                    qualified += 1
                    if len(selected) < limit:
                        selected.append((trial, session))
                    await ctx.run.events.emit(
                        SELECTOR_SAMPLE_ACCEPTED,
                        stage="selector",
                        trial_id=trial.id,
                        session_id=session.id,
                        turn_id=turn.id,
                        data={"input_tokens": input_tokens, "output_tokens": output_tokens},
                    )
                else:
                    await ctx.run.events.emit(
                        SELECTOR_SAMPLE_REJECTED,
                        stage="selector",
                        trial_id=trial.id,
                        session_id=session.id,
                        turn_id=turn.id,
                        data={"input_tokens": input_tokens, "output_tokens": output_tokens},
                    )
        if len(selected) < limit:
            raise ValueError(
                f"only {qualified} of {candidates} candidates satisfy "
                f"input_tokens>{input_gt} and output_tokens<{output_lt}; required {limit}"
            )
        kept: dict[str, list[Session]] = {}
        for trial, session in selected:
            kept.setdefault(trial.id, []).append(session)
        run.trials = [
            Trial(id=trial.id, sessions=kept[trial.id], metadata=dict(trial.metadata))
            for trial in run.trials
            if trial.id in kept
        ]
        run.measurements["selection"] = {
            "candidates": candidates,
            "qualified": qualified,
            "selected": len(selected),
            "input_tokens_gt": input_gt,
            "output_tokens_lt": output_lt,
        }
        run.link()
        await ctx.run.events.emit(
            SELECTOR_COMPLETED,
            stage="selector",
            data={"candidates": candidates, "qualified": qualified, "selected": len(selected)},
        )
        logger.info(
            "token selection completed run_id=%s candidates=%d qualified=%d selected=%d",
            run.id,
            candidates,
            qualified,
            len(selected),
        )
        return run

    @staticmethod
    def _single_turn(session: Session) -> Turn:
        if len(session.turns) != 1:
            raise ValueError(f"{session.id}: OpenQA selector requires exactly one Turn")
        return session.turns[0]

    @staticmethod
    def _input_text(turn: Turn) -> str:
        messages = turn.request.get("messages")
        if not isinstance(messages, list) or not messages:
            raise TypeError(f"{turn.id}: messages must be a non-empty list")
        content = [message.get("content") for message in messages if isinstance(message, dict)]
        if not content or not all(isinstance(value, str) for value in content):
            raise TypeError(f"{turn.id}: every message content must be text")
        return "\n".join(content)

    @staticmethod
    def _reference_output(turn: Turn) -> str:
        value = turn.metadata.get("reference_output")
        if not isinstance(value, str) or not value:
            raise TypeError(f"{turn.id}: reference_output must be non-empty text")
        return value


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        name="token-length",
        stage="selector",
        entrypoint=TokenLengthSelector,
        version="1",
        description="Select OpenQA samples by tokenizer input and reference-output length",
    ))


__all__ = ["TokenLengthSelector", "register"]
