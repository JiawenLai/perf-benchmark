from perf_benchmark.core.models import Run
from perf_benchmark.plugins.builtin.normalization.openqa import OpenQANormalization


async def test_normalization_builds_four_linked_levels(stage_context) -> None:
    run = Run(name="normalization", raw_records=[{
        "question": "what is throughput",
        "human_answers": ["work per second"],
        "chatgpt_answers": ["tasks completed per unit time"],
    }])

    result = await OpenQANormalization().normalize(
        run,
        stage_context("normalization", run=run),
    )

    assert result is run
    assert run.raw_records == []
    assert len(run.trials) == len(run.sessions) == len(run.turns) == 1
    assert run.turns[0].session_id == run.sessions[0].id
    assert run.turns[0].metadata["reference_output"] == (
        "tasks completed per unit time"
    )
    assert run.events[-1]["name"] == "normalization.record.completed"
