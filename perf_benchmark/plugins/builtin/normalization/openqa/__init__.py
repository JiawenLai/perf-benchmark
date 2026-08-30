from __future__ import annotations

import logging

from perf_benchmark.core.lifecycle import (
    NORMALIZATION_RECORD_COMPLETED,
    NORMALIZATION_RECORD_FAILED,
)
from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry

logger = logging.getLogger("perf_benchmark.normalization.openqa")


class OpenQANormalization:
    async def normalize(self, run: Run, ctx: StageContext) -> Run:
        sessions: list[Session] = []
        for index, record in enumerate(run.raw_records, start=1):
            try:
                question = record.get("question")
                if not isinstance(question, str) or not question.strip():
                    raise TypeError(f"record {index}: question must be a non-empty string")
                answers = record.get("chatgpt_answers")
                if not isinstance(answers, list) or not answers or not isinstance(answers[0], str):
                    raise TypeError(f"record {index}: chatgpt_answers[0] must be non-empty text")
                human_answers = record.get("human_answers", [])
                if not isinstance(human_answers, list):
                    raise TypeError(f"record {index}: human_answers must be a list")
                session_id = str(record.get("session_id") or record.get("id") or f"openqa-{index}")
                sessions.append(Session(id=session_id, turns=[Turn(
                    id=str(record.get("turn_id") or f"{session_id}:turn-1"),
                    request={"messages": [{"role": "user", "content": question}]},
                    metadata={
                        "source_index": index,
                        "reference_output": answers[0],
                        "human_answers": list(human_answers),
                    },
                )]))
            except Exception as exc:
                await ctx.run.events.emit(
                    NORMALIZATION_RECORD_FAILED,
                    stage="normalization",
                    data={"record_index": index, "error": f"{type(exc).__name__}: {exc}"},
                )
                raise
            await ctx.run.events.emit(
                NORMALIZATION_RECORD_COMPLETED,
                stage="normalization",
                session_id=session_id,
                turn_id=sessions[-1].turns[0].id,
                data={"record_index": index},
            )
        run.trials = [Trial(id=str(ctx.settings.get("trial_id", "trial-1")), sessions=sessions)]
        run.raw_records = []
        run.link()
        logger.info("OpenQA normalized run_id=%s sessions=%d", run.id, len(sessions))
        return run


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        name="openqa",
        stage="normalization",
        entrypoint=OpenQANormalization,
        version="1",
        description="Normalize OpenQA records into one-turn Sessions",
    ))


__all__ = ["OpenQANormalization", "register"]
