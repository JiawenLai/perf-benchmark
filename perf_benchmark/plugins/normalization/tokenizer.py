from __future__ import annotations

from pathlib import Path

from tokenizers import Tokenizer

from perf_benchmark.pipeline.context import StageContext


def load_tokenizer(ctx: StageContext) -> Tokenizer:
    path_value = ctx.settings.get("tokenizer_path")
    if not path_value:
        raise ValueError("normalization tokenizer_path is required")
    path = Path(str(path_value)).expanduser()
    if not path.is_absolute():
        path = ctx.base_dir / path
    if not path.is_file():
        raise ValueError("tokenizer.json does not exist")
    return Tokenizer.from_file(str(path))


__all__ = ["load_tokenizer"]
