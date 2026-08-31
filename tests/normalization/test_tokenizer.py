import pytest

from perf_benchmark.plugins.normalization.tokenizer import load_tokenizer


def test_load_tokenizer_resolves_relative_path(
    tokenizer_path,
    stage_context,
) -> None:
    ctx = stage_context(
        "normalization",
        {"tokenizer_path": tokenizer_path.name},
    )

    tokenizer = load_tokenizer(ctx)

    assert len(tokenizer.encode("one two three").ids) == 3


def test_load_tokenizer_requires_configured_path(stage_context) -> None:
    ctx = stage_context("normalization")

    with pytest.raises(
        ValueError,
        match="normalization tokenizer_path is required",
    ):
        load_tokenizer(ctx)
