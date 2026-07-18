from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version


class HuggingFaceTokenCounter:
    def __init__(
        self,
        model: str,
        *,
        trust_remote_code: bool = False,
        loader=None,
        backend_version: str | None = None,
    ) -> None:
        if not model:
            raise ValueError("tokenizer model must not be empty")
        if loader is None:
            try:
                from transformers import AutoTokenizer
            except ImportError as error:
                raise RuntimeError(
                    "HuggingFace token counting requires the tokenizers extra"
                ) from error
            loader = AutoTokenizer.from_pretrained
        if backend_version is None:
            try:
                backend_version = version("transformers")
            except PackageNotFoundError:
                backend_version = "injected"
        self.name = f"huggingface:{model}"
        trust_mode = "trust-remote-code" if trust_remote_code else "no-remote-code"
        self.version = f"1:{backend_version}:{trust_mode}"
        self._tokenizer = loader(model, trust_remote_code=trust_remote_code)

    def count(self, text: str) -> int:
        return len(self._tokenizer.encode(text, add_special_tokens=False))
