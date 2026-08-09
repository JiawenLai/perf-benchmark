from __future__ import annotations

from pydantic import BaseModel, ConfigDict, NonNegativeInt, PositiveInt, model_validator


class SelectionConfigModel(BaseModel):
    """The one fixed, demand-independent Selection Policy."""

    model_config = ConfigDict(extra="forbid")

    minimum_input_tokens: NonNegativeInt | None = None
    maximum_input_tokens: PositiveInt | None = None
    user_quota: PositiveInt | None = None

    @model_validator(mode="after")
    def validate_input_token_bounds(self) -> "SelectionConfigModel":
        if (
            self.minimum_input_tokens is not None
            and self.maximum_input_tokens is not None
            and self.minimum_input_tokens > self.maximum_input_tokens
        ):
            raise ValueError("selection minimum input token bound exceeds maximum")
        return self

    @property
    def requires_input_token_index(self) -> bool:
        return (
            self.minimum_input_tokens is not None
            or self.maximum_input_tokens is not None
        )
