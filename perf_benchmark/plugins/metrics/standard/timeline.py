"""Committed, replaceable 10-second buckets; formulas stay in Standard Metrics.

Late results update their request-start bucket. Token rates use completion time.
ITL uses the original event intervals in DuckDB, never quantiles of request means.
"""

from bisect import bisect_left, bisect_right
from itertools import islice
from time import monotonic

from perf_benchmark.core.models import MetricWindowMeasurement
from perf_benchmark.pipeline.contracts.results import MetricSeries
from perf_benchmark.pipeline.results.measurement import AttemptFact, OccupancyFact, SessionFact, TurnFact

BUCKET_NS = 10_000_000_000
STATISTICS = frozenset(("am", "hm", "p50", "p90", "p95", "p99", "min", "max"))
DISTRIBUTIONS = frozenset((
    "ttft", "tpot", "itl", "e2e", "input_tokens", "output_tokens", "prefill_throughput",
    "decode_throughput", "output_tokens_per_event_estimate", "speculative_acceptance_proxy",
))


class Timeline:
    def __init__(self):
        self.dirty = {}  # Trial -> sorted, disjoint half-open bucket intervals.
        self.recent_request_starts = {}  # Latest successful request start pending per Trial.
        self.recent_completions = {}
        self.last_occupancy = {}
        self.next_publish = monotonic() + 1

    def _mark(self, trial, start, end):
        if start >= end:
            return
        start = start // BUCKET_NS * BUCKET_NS
        end = (end + BUCKET_NS - 1) // BUCKET_NS * BUCKET_NS
        ranges = self.dirty.setdefault(trial, [])
        first = bisect_left(ranges, (start,))
        if first and ranges[first - 1][1] >= start:
            first -= 1
        last = first
        while last < len(ranges) and ranges[last][0] <= end:
            start, end = min(start, ranges[last][0]), max(end, ranges[last][1])
            last += 1
        ranges[first:last] = [(start, end)]

    def observe(self, facts, occupancy, pending):
        pending_times = None
        for fact in facts:
            if isinstance(fact, TurnFact) and not isinstance(fact, AttemptFact):
                for stamp, buckets in (
                    (fact.request_ns if fact.status == "succeeded" else None, self.recent_request_starts),
                    (fact.response_completed_ns, self.recent_completions),
                ):
                    if stamp is not None:
                        start = stamp // BUCKET_NS * BUCKET_NS
                        buckets[fact.trial_id] = max(start, buckets.get(fact.trial_id, start))
                for stamp in (fact.offered_ns, fact.admitted_ns, fact.request_ns, fact.first_ns, fact.response_completed_ns):
                    if stamp is not None:
                        self._mark(fact.trial_id, stamp, stamp + 1)
                if fact.request_ns is not None and fact.response_completed_ns is not None:
                    self._mark(fact.trial_id, fact.request_ns, fact.response_completed_ns)
            elif isinstance(fact, OccupancyFact) and fact.kind == "in_flight":
                previous_at = self.last_occupancy.get(fact.trial_id, (fact.at_ns, fact.value))[0]
                if fact.at_ns < previous_at:
                    # Only the interval before the next strictly later state changes.
                    # Include the bounded, not-yet-flushed batch in this lookup.
                    successor = occupancy.next_at(fact.trial_id, fact.kind, fact.at_ns)
                    if pending_times is None:
                        pending_times = {}
                        for trial, kind, at, _ in pending:
                            if kind == "in_flight":
                                pending_times.setdefault(trial, []).append(at)
                        for times in pending_times.values():
                            times.sort()
                    times = pending_times.get(fact.trial_id, ())
                    index = bisect_right(times, fact.at_ns)
                    if index < len(times):
                        successor = times[index] if successor is None else min(successor, times[index])
                    assert successor is not None
                    self._mark(fact.trial_id, fact.at_ns, successor)
                else:
                    self._mark(fact.trial_id, previous_at, fact.at_ns + 1)
                    self.last_occupancy[fact.trial_id] = (fact.at_ns, fact.value)
            elif isinstance(fact, SessionFact) and fact.offered_ns is not None:
                self._mark(fact.trial_id, fact.offered_ns, fact.offered_ns + 1)

    def _discard_bucket(self, trial, start):
        end = start + BUCKET_NS
        ranges = self.dirty[trial]
        index = bisect_left(ranges, (end,)) - 1
        first, stop = ranges[index]
        ranges[index:index + 1] = [(lo, hi) for lo, hi in ((first, start), (end, stop)) if lo < hi]
        if not ranges:
            del self.dirty[trial]
        for buckets in (self.recent_request_starts, self.recent_completions):
            if buckets.get(trial) == start:
                del buckets[trial]

    def emit(self, backend, *, force=False, final_trial=None):
        if not force and monotonic() < self.next_publish:
            return ()
        self.next_publish = monotonic() + 1
        final_occupancy = self.last_occupancy.get(final_trial)
        if final_occupancy is not None and final_occupancy[1] == 0:
            # Live emission may already have published the last bucket while it was open.
            at = final_occupancy[0]
            self._mark(final_trial, at, at + 1)
        if not self.dirty:
            return ()
        selected = ((trial, stamp) for trial in sorted(self.dirty)
                    for start, end in self.dirty[trial] for stamp in range(start, end, BUCKET_NS))
        if not force:
            latest = max(self.dirty, key=lambda trial: self.dirty[trial][-1][1])
            live = [(latest, self.dirty[latest][-1][1] - BUCKET_NS)]
            for buckets in (self.recent_request_starts, self.recent_completions):
                if buckets:
                    trial = max(buckets, key=buckets.__getitem__)
                    live.append((trial, buckets[trial]))
            # Reserve up to three slots for current data and always advance older backfill.
            live.extend(islice(selected, 4))
            selected = sorted(islice(dict.fromkeys(live), 4))
        backend._flush_pending(force=True)
        output = []
        for trial, start in selected:
            end, name = start + BUCKET_NS, f"timeline:{start}"
            succeeded = backend._one(
                "SELECT count(*) FROM turns WHERE trial_id=? AND request_ns>=? AND request_ns<? "
                "AND status='succeeded'", [trial, start, end],
            )[0]
            points = [p for p in backend._distribution_points(trial, name, start, end, succeeded, 0, request_only=True, statistics=STATISTICS)
                      if p.metric in DISTRIBUTIONS and p.statistic in STATISTICS]
            where = "trial_id=? AND response_completed_ns>=? AND response_completed_ns<?"
            params = [trial, start, end]
            completed = backend._one(f"SELECT count(*) FROM turns WHERE {where} AND status='succeeded'", params)[0]
            prompt = backend._usage_totals(where, params, "prompt", completed)
            completion = backend._usage_totals(where, params, "completion", completed)
            throughput = []
            backend._add_token_scalars(throughput, trial, name, BUCKET_NS / 1e9,
                                       prompt, completion, completed, (0, 0), (0, 0), 0)
            points.extend(p for p in throughput if p.metric in {
                "workload_prompt", "workload_completion", "workload_total",
            })
            for metric, count in zip(("offered_rps", "admitted_rps", "completed_rps"),
                                     backend._flow_counts(trial, start, end)):
                points.append(backend._point(trial, name, metric, "value", count / (BUCKET_NS / 1e9),
                                             "available", None, "final_turn_facts"))
            points.extend(backend._phase_occupancy_points(trial, name, start, end))
            session_rate = backend._one(
                "SELECT CASE WHEN count(*)>1 AND max(offered_ns)>min(offered_ns) "
                "THEN (count(*)-1)*1000000000.0/(max(offered_ns)-min(offered_ns)) END "
                "FROM sessions WHERE trial_id=? AND offered_ns>=? AND offered_ns<?", params,
            )[0]
            points.append(backend._point(trial, name, "actual_session_rate", "value", session_rate,
                                         "available" if session_rate is not None else "unavailable",
                                         None if session_rate is not None else "insufficient_arrivals", "session_offers"))
            observed = self.last_occupancy.get(trial)
            covered = observed is not None and (observed[0] >= end or
                      (final_trial == trial and observed[1] == 0))
            points.append(backend._point(
                trial, name, "actual_in_flight_concurrency", "value",
                backend._time_weighted(trial, "in_flight", start, end) if covered else None,
                "available" if covered else "unavailable",
                None if covered else "occupancy_not_observed" if observed is None else "bucket_in_progress",
                "scheduler",
            ))
            output.append(MetricSeries(trial, MetricWindowMeasurement(
                name, start, end, BUCKET_NS / 1e9, "available", None,
            ), tuple(points)))
        if force:
            self.dirty.clear()
            self.recent_request_starts.clear()
            self.recent_completions.clear()
        else:
            for trial, start in selected:
                self._discard_bucket(trial, start)
        return tuple(output)

    def release(self, trial):
        self.dirty.pop(trial, None)
        self.recent_request_starts.pop(trial, None)
        self.recent_completions.pop(trial, None)
        self.last_occupancy.pop(trial, None)
