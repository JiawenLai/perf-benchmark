from __future__ import annotations

from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeInt,
    PositiveInt,
    model_validator,
)

from perf_benchmark.core.models import SamplingGroupField, TrialDataPolicy


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AllSelectorPluginConfig(_StrictModel):
    kind: Literal["all"] = "all"


class InputTokenRangeSelectorPluginConfig(_StrictModel):
    kind: Literal["input-token-range"] = "input-token-range"
    minimum: NonNegativeInt | None = None
    maximum: PositiveInt | None = None

    @model_validator(mode="after")
    def validate_range(self):
        if self.minimum is None and self.maximum is None:
            raise ValueError("input-token-range requires minimum or maximum")
        if (
            self.minimum is not None
            and self.maximum is not None
            and self.minimum > self.maximum
        ):
            raise ValueError("input token minimum must not exceed maximum")
        return self


class FirstSelectorPluginConfig(_StrictModel):
    kind: Literal["first"] = "first"
    limit: PositiveInt


class HistoricalEarliestSelectorPluginConfig(_StrictModel):
    kind: Literal["historical-earliest"] = "historical-earliest"
    limit: PositiveInt


class StableRandomSelectorPluginConfig(_StrictModel):
    kind: Literal["stable-random"] = "stable-random"
    seed: int


class PerGroupQuotaSelectorPluginConfig(_StrictModel):
    kind: Literal["per-group-quota"] = "per-group-quota"
    per_group_count: PositiveInt
    group_field: SamplingGroupField
    seed: int


SelectorPluginConfig = Annotated[
    AllSelectorPluginConfig
    | InputTokenRangeSelectorPluginConfig
    | FirstSelectorPluginConfig
    | HistoricalEarliestSelectorPluginConfig
    | StableRandomSelectorPluginConfig
    | PerGroupQuotaSelectorPluginConfig,
    Field(discriminator="kind"),
]


class PreserveOrdererPluginConfig(_StrictModel):
    kind: Literal["preserve"] = "preserve"


class HistoricalStartTimeOrdererPluginConfig(_StrictModel):
    kind: Literal["historical-start-time"] = "historical-start-time"


class StableRandomOrdererPluginConfig(_StrictModel):
    kind: Literal["stable-random"] = "stable-random"
    seed: int


class HistoricalStartTimeOrderKeyPluginConfig(_StrictModel):
    kind: Literal["historical-start-time"] = "historical-start-time"
    direction: Literal["ascending", "descending"] = "ascending"


class StableRandomOrderKeyPluginConfig(_StrictModel):
    kind: Literal["stable-random"] = "stable-random"
    seed: int


OrdererKeyPluginConfig = Annotated[
    HistoricalStartTimeOrderKeyPluginConfig | StableRandomOrderKeyPluginConfig,
    Field(discriminator="kind"),
]


class CompositeOrdererPluginConfig(_StrictModel):
    kind: Literal["composite"] = "composite"
    keys: tuple[OrdererKeyPluginConfig, ...] = Field(min_length=1)


OrdererPluginConfig = Annotated[
    PreserveOrdererPluginConfig
    | HistoricalStartTimeOrdererPluginConfig
    | StableRandomOrdererPluginConfig
    | CompositeOrdererPluginConfig,
    Field(discriminator="kind"),
]


class SelectionConfigModel(_StrictModel):
    measured_count: PositiveInt | Literal["all"] | None = None
    measured_count_multiplier: PositiveInt | None = None
    measured_allocation: TrialDataPolicy = TrialDataPolicy.DISJOINT
    selectors: tuple[SelectorPluginConfig, ...] = ()
    orderer: OrdererPluginConfig = Field(default_factory=PreserveOrdererPluginConfig)

    @model_validator(mode="after")
    def validate_measured_quantity(self):
        if self.measured_count is not None and self.measured_count_multiplier is not None:
            raise ValueError(
                "selection.measured_count and selection.measured_count_multiplier are mutually exclusive"
            )
        return self

    @property
    def effective_measured_count(self) -> PositiveInt | Literal["all"]:
        return self.measured_count if self.measured_count is not None else "all"
