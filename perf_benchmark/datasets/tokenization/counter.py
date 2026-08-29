from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from perf_benchmark.datasets.tokenization.runtime import TokenizerRuntime


class TokenizersTokenCounter:
    def __init__(
        self,
        path: str | Path,
        *,
        resource_identity: str,
        backend_version: str | None = None,
    ) -> None:
        if backend_version is None:
            try:
                backend_version = version("tokenizers")
            except PackageNotFoundError:
                backend_version = "unavailable"
        if not resource_identity:
            raise ValueError("tokenizer resource identity must not be empty")
        self.resource_identity = resource_identity
        self.name = f"tokenizers-local:{path}"
        self.version = f"1:{backend_version}"
        self._runtime = TokenizerRuntime(path)

    def count(self, text: str) -> int:
        return len(self._runtime.encode(text, add_special_tokens=False))


__all__ = ["TokenizersTokenCounter"]
