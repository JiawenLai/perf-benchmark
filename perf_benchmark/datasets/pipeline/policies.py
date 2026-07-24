from __future__ import annotations

from dataclasses import dataclass, replace


@dataclass(frozen=True, slots=True)
class FixedOutputTokenTransform:
    output_tokens: int
    name, version = "fixed-output-tokens", "1"

    def __post_init__(self) -> None:
        if self.output_tokens <= 0:
            raise ValueError("fixed output tokens must be positive")

    def apply(self, normalized):
        return replace(normalized, expected_output_tokens=self.output_tokens)

    def fingerprint(self) -> dict[str, int]:
        return {"output_tokens": self.output_tokens}
