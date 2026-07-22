from __future__ import annotations

from dataclasses import dataclass, field, replace


@dataclass(frozen=True, slots=True)
class FixedOutputTokenPolicy:
    normalizer: object
    output_tokens: int
    name: str = field(init=False)
    version: str = field(init=False)

    def __post_init__(self) -> None:
        if self.output_tokens <= 0:
            raise ValueError("fixed output tokens must be positive")
        object.__setattr__(
            self, "name", f"{self.normalizer.name}:fixed-output:{self.output_tokens}"
        )
        object.__setattr__(self, "version", self.normalizer.version)

    def normalize(self, raw):
        return replace(
            self.normalizer.normalize(raw),
            expected_output_tokens=self.output_tokens,
        )
