"""Probability decisions use mock Turn controls, without HTTP or result storage."""

from time import perf_counter_ns
from pathlib import Path
from collections.abc import Mapping

import pytest

from perf_benchmark.core.models import Turn
from perf_benchmark.app.config import load_config
from perf_benchmark.pipeline.contracts.executor import AttemptResult
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.scheduling.mechanics import SchedulerBase
from perf_benchmark.plugins import create_registry


def strategy(settings, *, seed=0):
    plugin = create_registry().bind(
        "scheduler", "single-turn-closed-loop", {"max_concurrency": 1, **settings},
    ).plugin
    assert isinstance(plugin, SchedulerBase)
    return plugin.create_strategy(next(iter(plugin.trial_plans())), perf_counter_ns(), seed=seed)


def turn(index=0, run="first"):
    return Turn(
        id=f"{run}:turn-{index}", session_id=f"{run}:session-{index}",
        request_payload_ref=PayloadRef(0, 0),
        metadata={"source_session_id": str(index), "source_turn_id": "question", "source_order": index},
    )


class Control:
    stop_reason = None
    session_ordinal = 0

    def __init__(self, turn, results):
        self.turn, self.results = turn, iter(results)
        self.attempt = 0
        self.delays = []

    async def send(self):
        self.attempt += 1
        return AttemptResult(self.turn.id, self.attempt, **next(self.results))

    async def retry(self, delay):
        self.delays.append(delay)
        return await self.send()


@pytest.mark.parametrize("probability,expected", [(0, 1), (1, 3)])
async def test_successful_resends_obey_probability_and_attempt_limit(probability, expected):
    policy = strategy({"retry": {
        "model": "constant", "on_status": ["succeeded"], "probability": probability,
        "max_attempts": 3, "delay_s": 0.25,
    }})
    item = turn()
    control = Control(item, [{"status": "succeeded"}] * 3)
    result = await policy.run_turn(item, control)
    assert result is not None
    assert result.status == "succeeded"
    assert result.attempt == expected
    assert control.delays == [0.25] * (expected - 1)


@pytest.mark.parametrize("result,expected", [
    ({"status": "succeeded"}, 2),
    ({"status": "failed", "retryable": True}, 2),
    ({"status": "failed", "retryable": False}, 1),
    ({"status": "failed", "retryable": True, "recoverable": False}, 1),
    ({"status": "succeeded", "recoverable": False}, 1),
    ({"status": "failed", "retryable": True, "fatal_error": RuntimeError("fatal")}, 1),
    ({"status": "cancelled", "retryable": True}, 1),
])
async def test_retry_never_replays_cancelled_unsafe_or_fatal_results(result, expected):
    policy = strategy({"retry": {"on_status": ["succeeded", "failed"], "max_attempts": 2}})
    item = turn()
    control = Control(item, [result, {"status": "succeeded"}])
    final = await policy.run_turn(item, control)
    assert final is not None and final.attempt == expected


def test_default_retry_does_not_resend_success():
    policy = strategy({"retry": {"max_attempts": 3}})
    assert policy.retry_delay(turn(), AttemptResult("turn", 1), session_ordinal=0) is None


def test_probability_example_loads_through_the_cli_yaml_parser():
    config, _ = load_config(Path(__file__).parents[2] / "examples/openqa-probability.yaml")
    scheduler = config["pipeline"]["scheduler"]
    settings = create_registry().bind(
        "scheduler", scheduler["plugin"], scheduler["settings"],
    ).settings
    assert isinstance(settings, Mapping)
    retry, cancel = settings["retry"], settings["cancel"]
    assert isinstance(retry, Mapping) and isinstance(cancel, Mapping)
    assert retry["on_status"] == ("succeeded", "failed")
    assert retry["model"] == cancel["model"] == "constant"
    assert config["seed"] == 42 and "seed" not in settings and "seed" not in retry and "seed" not in cancel


@pytest.mark.parametrize("trigger", [
    {"after_outputs": 5}, {"after_outputs": {"min": 3, "max": 20}},
    {"after_first_output_ms": 0}, {"after_first_output_ms": 100},
])
def test_cancel_zero_never_arms_a_trigger(trigger):
    policy = strategy({"cancel": {"model": "constant", "probability": 0, **trigger}})
    plan = policy.plan_attempt(turn(), 1, session_ordinal=0)
    assert plan.after_outputs is None and plan.after_first_output_ms is None


def test_cancel_range_is_inclusive_and_reproducible_across_trials_and_order():
    settings = {"cancel": {"model": "constant", "probability": 0.4,
                           "after_outputs": {"min": 3, "max": 7}}}
    left, right = strategy(settings, seed=29), strategy(settings, seed=29)
    forward = {i: left.plan_attempt(turn(i), 1, session_ordinal=i) for i in range(1000)}
    backward = {i: right.plan_attempt(turn(i, "second"), 1, session_ordinal=i) for i in reversed(range(1000))}
    assert forward == backward
    counts = [plan.after_outputs for plan in forward.values() if plan.after_outputs is not None]
    assert set(counts) == set(range(3, 8))
    assert 330 < len(counts) < 470
    assert any(left.plan_attempt(turn(i), 2, session_ordinal=i) != forward[i] for i in range(100))


def test_shared_seed_keeps_retry_and_cancel_decisions_independent():
    settings = {"retry": {"model": "constant", "on_status": ["succeeded"], "probability": 0.4,
                           "max_attempts": 3},
                "cancel": {"model": "constant", "probability": 0.4,
                           "after_outputs": 5}}
    first = strategy(settings, seed=17)
    other_cancel = strategy({**settings, "cancel": {**settings["cancel"], "probability": 0.8}}, seed=17)
    other_retry = strategy({**settings, "retry": {**settings["retry"], "probability": 0.8}}, seed=17)
    other_seed = strategy(settings, seed=18)
    retries, cancels, changed_retry, changed_cancel = [], [], [], []
    for i in range(500):
        item = turn(i)
        result = AttemptResult(item.id, 1)
        retry = first.retry_delay(item, result, session_ordinal=i)
        cancel = first.plan_attempt(item, 1, session_ordinal=i)
        assert other_cancel.retry_delay(item, result, session_ordinal=i) == retry
        assert other_retry.plan_attempt(item, 1, session_ordinal=i) == cancel
        retries.append(retry is not None)
        cancels.append(cancel.after_outputs is not None)
        changed_retry.append(other_seed.retry_delay(item, result, session_ordinal=i) is not None)
        changed_cancel.append(other_seed.plan_attempt(item, 1, session_ordinal=i).after_outputs is not None)
    assert retries != cancels
    assert retries != changed_retry and cancels != changed_cancel
    assert 150 < sum(retries) < 250


def test_cycle_occurrences_draw_independently_without_reading_dataset_metadata():
    policy = strategy({"cancel": {"probability": 0.4, "after_outputs": 3}})
    item = turn()
    outcomes = [policy.plan_attempt(item, 1, session_ordinal=i) for i in range(1000)]
    assert 330 < sum(plan.after_outputs is not None for plan in outcomes) < 470
    item.metadata.clear()
    assert [policy.plan_attempt(item, 1, session_ordinal=i) for i in range(1000)] == outcomes


def test_shared_seed_keeps_poisson_arrivals_independent_of_scenario_draws():
    plugin = create_registry().bind("scheduler", "single-turn-open-loop", {
        "request_rate": 10, "max_pending_requests": 100,
        "arrival_distribution": "poisson",
        "retry": {"on_status": ["succeeded"], "probability": 0.4, "max_attempts": 2},
        "cancel": {"probability": 0.4, "after_outputs": {"min": 3, "max": 10}},
    }).plugin
    assert isinstance(plugin, SchedulerBase)
    plan = next(iter(plugin.trial_plans()))
    left = plugin.create_strategy(plan, perf_counter_ns(), seed=42)
    right = plugin.create_strategy(plan, perf_counter_ns(), seed=42)
    for i in range(100):
        left.plan_attempt(turn(i), 1, session_ordinal=i)
        left.retry_delay(turn(i), AttemptResult("turn", 1), session_ordinal=i)
    assert left.session_clock is not None and right.session_clock is not None
    assert [left.session_clock.interval_ns() for _ in range(20)] == [
        right.session_clock.interval_ns() for _ in range(20)
    ]


@pytest.mark.parametrize("section", ["retry", "cancel"])
@pytest.mark.parametrize("extra", [
    {"model": "bernoulli"}, {"model": ["constant"]}, {"probability": -0.1},
    {"probability": 1.1}, {"probability": True}, {"probability": "0.2"},
    {"probability": float("nan")}, {"probability": float("inf")},
    {"seed": 17}, {"unknown": 1},
])
def test_probability_settings_are_strict(section, extra):
    value = {"after_outputs": 3} if section == "cancel" else {}
    with pytest.raises((TypeError, ValueError)):
        strategy({section: {**value, **extra}})


@pytest.mark.parametrize("seed", [42, True, 1.5, "42", None, float("nan")])
def test_seed_is_no_longer_a_scheduler_setting(seed):
    with pytest.raises(ValueError, match="unknown scheduler settings: seed"):
        strategy({"seed": seed})


@pytest.mark.parametrize("settings", [
    {"retry": {"on_status": []}}, {"retry": {"on_status": ["cancelled"]}},
    {"retry": {"on_status": ["succeeded", "succeeded"]}}, {"retry": {"on_status": "succeeded"}},
    {"cancel": None}, {"cancel": {}}, {"cancel": {"after_outputs": 0}},
    {"cancel": {"after_outputs": True}}, {"cancel": {"after_outputs": {"min": 2}}},
    {"cancel": {"after_outputs": {"min": 5, "max": 3}}},
    {"cancel": {"after_outputs": {"min": 1, "max": 2.5}}},
    {"cancel": {"after_outputs": 3, "after_first_output_ms": 1}},
    {"cancel": {"after_outputs": 3}, "control": {"after_outputs": 2}},
])
def test_invalid_triggers_and_retry_statuses_fail_at_configuration(settings):
    with pytest.raises((TypeError, ValueError)):
        strategy(settings)


@pytest.mark.parametrize("name,settings", [
    ("single-turn-closed-loop", {"max_concurrency": 1}),
    ("single-turn-open-loop", {"request_rate": 1, "max_pending_requests": 2}),
    ("multi-turn-closed-loop", {"max_concurrency": 1, "max_active_sessions": 2}),
    ("multi-turn-open-loop", {"session_rate": 1, "request_rate": 2,
                              "max_pending_requests": 2, "max_pending_sessions": 2}),
])
def test_all_scheduler_plugins_use_the_same_probability_policy(name, settings):
    plugin = create_registry().bind("scheduler", name, {
        **settings,
        "retry": {"model": "constant", "on_status": ["succeeded"], "max_attempts": 2},
        "cancel": {"model": "constant", "probability": 1, "after_outputs": 5},
    }).plugin
    assert isinstance(plugin, SchedulerBase)
    policy = plugin.create_strategy(next(iter(plugin.trial_plans())), perf_counter_ns(), seed=42)
    assert policy.seed == 42
    assert policy.plan_attempt(turn(), 1, session_ordinal=0).after_outputs == 5
    assert policy.retry_delay(turn(), AttemptResult("turn", 1), session_ordinal=0) == 0.2
