import pytest

from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.plugins.builtin.selector.token_length import TokenLengthSelector


def _selection_run() -> Run:
    sessions = []
    for index, counts in enumerate(((21, 2), (22, 3), (20, 2), (25, 50))):
        input_count, output_count = counts
        sessions.append(Session(id=f"s{index}", turns=[Turn(
            request={
                "messages": [{
                    "role": "user",
                    "content": " ".join(["x"] * input_count),
                }]
            },
            metadata={"reference_output": " ".join(["y"] * output_count)},
        )]))
    run = Run(name="selection", trials=[Trial(id="trial", sessions=sessions)])
    run.link()
    return run


async def test_selector_uses_strict_boundaries_and_limit(
    tokenizer_path,
    stage_context,
) -> None:
    run = _selection_run()
    settings = {
        "tokenizer_path": str(tokenizer_path),
        "input_tokens_gt": 20,
        "output_tokens_lt": 50,
        "limit": 2,
    }

    result = await TokenLengthSelector().select(
        run,
        stage_context("selector", settings, run),
    )

    assert result is run
    assert [session.id for session in run.sessions] == ["s0", "s1"]
    assert [turn.metadata["input_tokens"] for turn in run.turns] == [21, 22]
    assert [turn.metadata["reference_output_tokens"] for turn in run.turns] == [2, 3]


async def test_selector_fails_when_qualified_supply_is_short(
    tokenizer_path,
    stage_context,
) -> None:
    run = _selection_run()
    with pytest.raises(ValueError, match="required 3"):
        await TokenLengthSelector().select(
            run,
            stage_context("selector", {
                "tokenizer_path": str(tokenizer_path),
                "input_tokens_gt": 20,
                "output_tokens_lt": 50,
                "limit": 3,
            }, run),
        )
