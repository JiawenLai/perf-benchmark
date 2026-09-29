"""Sampled lifecycle probes; installed only by the benchmark --profile option."""
import asyncio
from collections import Counter
from time import perf_counter_ns
from weakref import WeakKeyDictionary


def instrument(runtime, result):
    counts = Counter()
    last = WeakKeyDictionary()
    for name in ("prepare_attempt", "execute_attempt", "release", "close_session"):
        original = getattr(runtime, name)

        async def measured(*args, _name=name, _original=original, **kwargs):
            counts[_name] += 1
            sampled = counts[_name] % 128 == 0
            before = perf_counter_ns()
            task = asyncio.current_task()
            if _name == "prepare_attempt" and sampled and task in last:
                result.profile_samples.setdefault("refill_before_prepare_ms", []).append((before - last[task]) / 1e6)
            try:
                value = await _original(*args, **kwargs)
                if _name == "execute_attempt" and value.request.response_completed_ns is not None:
                    last[task] = value.request.response_completed_ns
                    if sampled:
                        result.profile_samples.setdefault("native_completed_to_python_ms", []).append(
                            (perf_counter_ns() - value.request.response_completed_ns) / 1e6)
                return value
            finally:
                if sampled:
                    result.profile_samples.setdefault(_name + "_wall_ms", []).append((perf_counter_ns() - before) / 1e6)
                    # Thread CPU spans awaits and includes other loop tasks;
                    # deliberately not reported as this request's CPU cost.
        setattr(runtime, name, measured)


def discard_consumers(metrics, saver):
    """Keep Host handoff/snapshot costs, omit both backend workloads.

    Never produces a valid Run artifact. Used only to falsify backend contention.
    """
    from perf_benchmark.pipeline.contracts.metrics import MetricUpdate
    from perf_benchmark.pipeline.results.measurement import AttemptFact, OccupancyFact, SessionFact

    def consume(facts):
        return tuple(MetricUpdate("attempt" if isinstance(f, AttemptFact) else "session" if isinstance(f, SessionFact) else "turn",
                                  f.id, {}, f.attempts if isinstance(f, AttemptFact) else 0)
                     for f in facts if not isinstance(f, OccupancyFact))
    metrics.backend.consume = consume
    saver.backend.write_batch = lambda records: None

