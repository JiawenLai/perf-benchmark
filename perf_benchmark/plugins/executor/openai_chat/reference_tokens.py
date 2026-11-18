"""Local AISBench Chat retokenization on the worker that owns the prepared body."""

from collections.abc import Sequence

import orjson

from perf_benchmark.core.tokenization import load_local_tokenizer, resolve_tokenizer_path


def _is_multimodal(messages: list) -> bool:
    # The pinned is_mm_prompt returns immediately on scalar content. Thus a
    # leading system string and a leading list of text parts behave differently.
    for message in messages:
        parts = message.get("content")
        if not isinstance(parts, list):
            return False
        if any(part.get("type") in {"text", "image_url", "video_url", "audio_url"} for part in parts):
            return True
    return False


class ReferenceTokenizer:
    def __init__(self, path) -> None:
        try:
            self._tokenizer = load_local_tokenizer(resolve_tokenizer_path(path), generic_fallback=True)
        except Exception:
            raise ValueError("cannot load the configured local tokenizer for AISBench Chat") from None

    def count(self, body_segments: Sequence[bytes | memoryview], prediction: tuple[str, str],
              *, need_input: bool, need_output: bool) -> dict[str, int]:
        """Count requested fields independently; an absent key means unobservable."""
        result = {}
        if need_input:
            try:
                result["prompt_tokens"] = self._input_count(body_segments)
            except Exception:
                # Template and fallback errors can contain verbatim private messages.
                pass
        if need_output:
            try:
                reasoning, content = prediction
                if isinstance(reasoning, str) and isinstance(content, str):
                    text = reasoning + "</think>" + content if reasoning and content else reasoning or content
                    # recursive_update turns the empty prediction into None; the
                    # native tokenizer returns [] before adding any special tokens.
                    result["completion_tokens"] = self._count_text(text) if text else 0
            except Exception:
                pass
        return result

    def _input_count(self, body_segments: Sequence[bytes | memoryview]) -> int:
        messages = orjson.loads(body_segments[0] if len(body_segments) == 1 else b"".join(body_segments))["messages"]
        if not isinstance(messages, list):
            raise ValueError("expected Chat messages")
        # recursive_update turns an empty list into None and returns nonempty
        # lists intact, including nested falsy values inside each message.
        if not messages or _is_multimodal(messages):
            return 0
        try:
            text = self._tokenizer.apply_chat_template(messages, add_generation_prompt=True, tokenize=False)
        except Exception:
            text = "".join(message.get("content", "") for message in messages)
        return self._count_text(text)

    def _count_text(self, text: str) -> int:
        # Rendering and then applying the model's special-token processor differs
        # from apply_chat_template(tokenize=True), which disables that processor.
        return len(self._tokenizer.encode(text, add_special_tokens=True, verbose=False))
