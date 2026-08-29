from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version
import logging
import time

_LOG = logging.getLogger(__name__)


class TransformersTokenCounter:
    def __init__(
        self,
        path: str,
        *,
        trust_remote_code: bool = False,
        resource_identity: str,
        loader=None,
        backend_version: str | None = None,
    ) -> None:
        if backend_version is None:
            try:
                backend_version = version("transformers")
            except PackageNotFoundError:
                backend_version = "unavailable"
        if not resource_identity:
            raise ValueError("tokenizer resource identity must not be empty")
        self.resource_identity = resource_identity
        self.name = f"transformers-local:{path}"
        trust_mode = "trust-remote-code" if trust_remote_code else "no-remote-code"
        self.version = f"3:{backend_version}:{trust_mode}"
        self._path = path
        self._trust_remote_code = trust_remote_code
        self._loader = loader
        self._tokenizer = None

    def count(self, text: str) -> int:
        if self._tokenizer is None:
            loader = self._loader
            if loader is None:
                try:
                    from transformers import AutoTokenizer
                except ImportError as error:
                    raise RuntimeError(
                        "local token counting requires the tokenizers extra"
                    ) from error
                loader = AutoTokenizer.from_pretrained
            _LOG.debug("tokenizer_load_begin path=%s", self._path)
            started = time.perf_counter()
            self._tokenizer = loader(
                self._path,
                trust_remote_code=self._trust_remote_code,
                local_files_only=True,
            )
            _LOG.debug(
                "tokenizer_load_complete path=%s elapsed_s=%.3f",
                self._path,
                time.perf_counter() - started,
            )
        return len(self._tokenizer.encode(text, add_special_tokens=False))
