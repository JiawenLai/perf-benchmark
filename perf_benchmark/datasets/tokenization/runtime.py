from __future__ import annotations

import logging
from pathlib import Path
import time


_LOG = logging.getLogger(__name__)


def tokenizer_json_path(path: str | Path) -> Path:
    source = Path(path).expanduser().resolve()
    candidate = source / "tokenizer.json" if source.is_dir() else source
    if candidate.name != "tokenizer.json" or not candidate.is_file():
        raise ValueError(f"tokenizer.json does not exist: {candidate}")
    return candidate


class TokenizerRuntime:
    """Small runtime surface shared by counting and generated corpora."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._tokenizer = None

    def encode(self, text: str, *, add_special_tokens: bool = False) -> list[int]:
        return self._load().encode(text, add_special_tokens=add_special_tokens).ids

    def decode(self, token_ids) -> str:
        return self._load().decode(list(token_ids), skip_special_tokens=True)

    @property
    def vocab_size(self) -> int:
        return self._load().get_vocab_size(with_added_tokens=True)

    @property
    def all_special_ids(self) -> tuple[int, ...]:
        return tuple(
            token_id
            for token_id, token in self._load().get_added_tokens_decoder().items()
            if token.special
        )

    def _load(self):
        if self._tokenizer is None:
            try:
                from tokenizers import Tokenizer
            except ImportError as error:
                raise RuntimeError("tokenizer loading requires the tokenizers extra") from error
            tokenizer_file = tokenizer_json_path(self.path)
            _LOG.info("tokenizer_load_begin path=%s", tokenizer_file)
            started = time.perf_counter()
            self._tokenizer = Tokenizer.from_file(str(tokenizer_file))
            _LOG.info(
                "tokenizer_load_complete path=%s elapsed_s=%.3f",
                tokenizer_file,
                time.perf_counter() - started,
            )
        return self._tokenizer


__all__ = ["TokenizerRuntime", "tokenizer_json_path"]
