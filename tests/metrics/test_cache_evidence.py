"""Successful requests with missing cached tokens do not publish a zero total."""

import pytest

from perf_benchmark.pipeline.contracts.facts import (
    LoadProfile,
    RepetitionPlan,
    ResourceLimits,
    TrialFact,
    TrialSchedulingFact,
)
from perf_benchmark.plugins.metrics.standard.backend import StandardMetricsBackend
from tests.metrics.test_groups import fact


@pytest.fixture
def backend():
    result = StandardMetricsBackend({}, seed=0)
    result.open()
    try:
        yield result
    finally:
        result.close()


def _points(backend, *turns):
    backend.consume(turns)
    report = backend.finalize_trial(TrialFact(
        "trial", "succeeded", LoadProfile("test"), ResourceLimits(1, 1, 1),
        None, RepetitionPlan(), TrialSchedulingFact(), execution_status="succeeded",
    ))
    return {
        point.metric: point
        for point in report.points
        if point.window == "overall" and point.statistic == "value"
    }


def _assert_unavailable(point, reason):
    assert point.value is None
    assert point.availability == "unavailable"
    assert point.unavailable_reason == reason
    assert point.source is None


def test_partial_cached_tokens_do_not_publish_the_observed_subset_as_the_total(backend):
    points = _points(
        backend,
        fact("cold", prompt=2110, completion=16, cached=None),
        fact("warm", prompt=2110, completion=16, cached=2048),
    )
    _assert_unavailable(points["total_cached_tokens"], "partial_usage")
    _assert_unavailable(points["token_cache_hit_requests"], "partial_usage")
    _assert_unavailable(points["token_cache_token_hit_rate"], "partial_usage")
    _assert_unavailable(points["total_new_prompt_tokens"], "partial_usage")
    assert points["token_cache_observable_requests"].value == 1
    assert points["token_cache_observable_requests"].availability == "available"
    assert points["token_cache_observation_rate"].value == pytest.approx(0.5)
    assert points["total_cached_tokens"].value != 2048
    assert points["total_cached_tokens"].value != 0


def test_no_cached_tokens_on_successful_requests_are_unavailable_not_zero(backend):
    points = _points(
        backend,
        fact("a", prompt=2110, completion=16, cached=None),
        fact("b", prompt=2110, completion=16, cached=None),
    )
    _assert_unavailable(points["total_cached_tokens"], "usage_not_reported")
    _assert_unavailable(points["token_cache_hit_requests"], "usage_not_reported")
    _assert_unavailable(points["token_cache_token_hit_rate"], "usage_not_reported")
    assert points["token_cache_observable_requests"].value == 0
    assert points["total_prompt_tokens"].value == 4220
    assert points["total_prompt_tokens"].availability == "available"


def test_explicit_zero_cached_tokens_stay_an_observed_miss(backend):
    points = _points(
        backend,
        fact("a", prompt=2110, completion=16, cached=0),
        fact("b", prompt=2110, completion=16, cached=0),
    )
    assert points["total_cached_tokens"].value == 0
    assert points["total_cached_tokens"].availability == "available"
    assert points["total_cached_tokens"].source == "server_usage"
    assert points["token_cache_hit_requests"].value == 0
    assert points["token_cache_token_hit_rate"].value == 0.0
    assert points["token_cache_observable_requests"].value == 2
    assert points["total_new_prompt_tokens"].value == 4220
