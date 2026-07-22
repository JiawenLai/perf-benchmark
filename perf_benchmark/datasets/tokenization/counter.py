from __future__ import annotations

from importlib.metadata import version


class TransformersTokenCounter:
    def __init__(
        self,
        path: str,
        *,
        trust_remote_code: bool = False,
        fingerprint: str = "",
        loader=None,
        backend_version: str | None = None,
    ) -> None:
        if loader is None:
            try:
                from transformers import AutoTokenizer
            except ImportError as error:
                raise RuntimeError(
                    "local token counting requires the tokenizers extra"
                ) from error
            loader = AutoTokenizer.from_pretrained
        backend_version = backend_version or version("transformers")
        self.fingerprint = fingerprint
        self.name = f"transformers-local:{path}"
        trust_mode = "trust-remote-code" if trust_remote_code else "no-remote-code"
        self.version = f"2:{backend_version}:{trust_mode}:{fingerprint or 'unverified'}"
        self._tokenizer = loader(
            path,
            trust_remote_code=trust_remote_code,
            local_files_only=True,
        )

    def count(self, text: str) -> int:
        return len(self._tokenizer.encode(text, add_special_tokens=False))
