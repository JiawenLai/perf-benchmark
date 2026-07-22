"""Dependency-free benchmark domain models and runtime facts."""

# Same-name aliases are the static-analysis marker for intentional public re-exports.
from perf_benchmark.core.models import (
    ArrivalKind as ArrivalKind,
    CachePolicy as CachePolicy,
    ConversationSampling as ConversationSampling,
    CriteriaLogic as CriteriaLogic,
    ExhaustionPolicy as ExhaustionPolicy,
    MetricName as MetricName,
    ReadyDispatch as ReadyDispatch,
    SamplingGroupField as SamplingGroupField,
    SamplingOrderer as SamplingOrderer,
    SamplingSelector as SamplingSelector,
    SessionErrorAction as SessionErrorAction,
    ThinkTimeDistribution as ThinkTimeDistribution,
    TrialDataPolicy as TrialDataPolicy,
    TuningStrategy as TuningStrategy,
)
