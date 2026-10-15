"""Opt-in correlated lifecycle diagnostics, never imported by production runs."""
from contextvars import ContextVar
import gc
from pathlib import Path
from sys import platform
from threading import get_ident, get_native_id
from time import perf_counter_ns


def _thread_schedstat(previous):
    """Intrusive profile-only read; runnable wait is not a GIL-wait measurement.

    Linux exposes runtime ns, runqueue wait ns, timeslices in this order:
    https://docs.kernel.org/scheduler/sched-stats.html
    Availability follows observed counters, not kernel.sched_schedstats: Linux
    6.8's per-task ABI is compiled under CONFIG_SCHED_INFO independently.
    """
    if platform != "linux":
        return {"availability": "unavailable", "reason": "unsupported_platform"}
    start = perf_counter_ns()
    try:
        text = Path("/proc/thread-self/schedstat").read_text()
    except OSError as exc:
        return {"availability": "unavailable", "reason": "read_failed",
                "error": type(exc).__name__, "read_start_ns": start,
                "read_end_ns": perf_counter_ns()}
    sample = {"availability": "available", "read_start_ns": start,
              "read_end_ns": perf_counter_ns()}
    try:
        counters = tuple(int(value) for value in text.split())
        if len(counters) != 3 or any(value < 0 for value in counters):
            raise ValueError("expected three nonnegative schedstat counters")
    except ValueError:
        return {**sample, "availability": "unavailable", "reason": "invalid_counters"}
    names = ("runtime_ns", "runqueue_wait_ns", "timeslices")
    sample.update(zip(names, counters))
    if not any(counters):
        return {**sample, "availability": "unavailable", "reason": "inactive_counters"}
    if previous is None or previous["availability"] != "available":
        delta = {"availability": "unavailable", "reason": "previous_sample_unavailable"}
    else:
        values = {name: sample[name] - previous[name] for name in names}
        delta = ({"availability": "unavailable", "reason": "counters_regressed"}
                 if any(value < 0 for value in values.values())
                 else {"availability": "available", **values})
    return {**sample, "interval_delta": delta}


class ExecutionProbe:
    def __init__(self, result, sample_every=128, limit=4096):
        self.result, self.sample_every, self.limit = result, sample_every, limit
        self.lane = ContextVar("benchmark_worker", default=None)
        self.pending, self.active, self.current = {}, {}, {}
        self.dropped = self.completed_samples = 0
        self.lane_counts = {}
        self.rows = []
        self.scheduler_traces, self.scheduler_offers = [], 0
        self.timeline = {"gc_collections": [], "writer_batches": [], "loop_gaps": [],
                         "loop_schedstat": [],
                         "loop_schedstat_source": "/proc/thread-self/schedstat",
                         "loop_schedstat_scope": ("intrusive profile-only per-tick proc read; "
                                                  "deltas span proc reads, not loop intervals"),
                         "dropped": {"gc_collections": 0, "writer_batches": 0,
                                     "loop_gaps": 0, "loop_schedstat": 0}}
        self.previous_loop_tick = None

    def worker_started(self, index):
        self.lane.set(index)

    def duration(self, name, start, end):
        if start is not None and end is not None:
            self.result.profile_samples.setdefault(name, []).append((end - start) / 1e6)

    def report(self):
        return {"scope": "intrusive sampled diagnostics; not a qualification run",
                "formal_result_claim": False,
                "sample_every": self.sample_every, "sample_limit": self.limit,
                "dropped_samples": self.dropped,
                "incomplete_samples": self.completed_samples - len(self.rows) - self.dropped,
                "refill_traces": self.rows, "scheduler_traces": self.scheduler_traces,
                "runtime_timeline": self.timeline}

    def timeline_row(self, lane, row):
        if len(self.timeline[lane]) < self.limit:
            self.timeline[lane].append(row)
        else:
            self.timeline["dropped"][lane] += 1

    def record_gc(self, generation, start_ns, end_ns, thread_cpu_ns, thread_id):
        # Called by the harness's existing callback; adds no second GC observer.
        self.timeline_row("gc_collections", {"generation": generation,
            "start_ns": start_ns, "end_ns": end_ns, "wall_ns": end_ns - start_ns,
            "thread_cpu_ns": thread_cpu_ns, "thread_id": thread_id})

    def record_batch(self, kind, start_ns, end_ns, thread_cpu_ns, thread_id):
        if end_ns - start_ns >= 1_000_000:
            self.timeline_row("writer_batches", {"kind": kind,
                "start_ns": start_ns, "end_ns": end_ns, "wall_ns": end_ns - start_ns,
                "thread_cpu_ns": thread_cpu_ns, "thread_id": thread_id})

    def loop_tick(self, expected_ns, observed_ns, observed_thread_cpu_ns):
        previous = self.previous_loop_tick
        if previous is None:
            self.timeline["loop_thread_id"] = get_ident()
            self.timeline["loop_native_thread_id"] = get_native_id()
        schedstat = _thread_schedstat(previous[2] if previous else None)
        self.timeline["loop_schedstat_status"] = schedstat
        self.previous_loop_tick = observed_ns, observed_thread_cpu_ns, schedstat
        lag_ns = observed_ns - expected_ns
        if lag_ns >= 5_000_000:
            # The CPU delta includes all loop-thread work between monitor ticks.
            # Low CPU during a wall gap alone cannot distinguish GIL waiting
            # from OS descheduling; correlate with GC/batch spans before inferring.
            self.timeline_row("loop_gaps", {"expected_ns": expected_ns,
                "observed_ns": observed_ns, "lag_ns": lag_ns,
                "interval_start_ns": previous[0] if previous else None,
                "interval_wall_ns": observed_ns - previous[0] if previous else None,
                "interval_thread_cpu_ns": observed_thread_cpu_ns - previous[1] if previous else None})
            # A prior proc read can itself overrun the next monitor deadline.
            self.timeline_row("loop_schedstat", {"expected_ns": expected_ns,
                "observed_ns": observed_ns,
                "previous_read_start_ns": previous[2].get("read_start_ns") if previous else None,
                "previous_read_end_ns": previous[2].get("read_end_ns") if previous else None,
                **schedstat})

    def scheduler(self, strategy):
        clock = strategy.session_clock
        if clock is None:
            return
        offer, arrive = strategy.offer_session, clock.arrive
        current, previous = None, None

        async def measured_arrive(deadline):
            current["arrival_entered_ns"] = perf_counter_ns()
            try:
                return await arrive(deadline)
            finally:
                current["arrival_completed_ns"] = perf_counter_ns()

        async def measured_offer(session):
            nonlocal current, previous
            self.scheduler_offers += 1
            current = {"session_id": session.id, "ordinal": session.ordinal,
                       "offer_begin_ns": perf_counter_ns(), "next_target_ns": clock.next_ns,
                       "previous_offer_end_ns": previous}
            try:
                admission = await offer(session)
                current.update(target_ns=admission.target_ns, offered_ns=admission.offered_ns)
                return admission
            finally:
                current["offer_end_ns"] = previous = perf_counter_ns()
                for name, begin, end in (
                    ("scheduler_offer_wall_ms", "offer_begin_ns", "offer_end_ns"),
                    ("scheduler_arrival_wall_ms", "arrival_entered_ns", "arrival_completed_ns"),
                    ("scheduler_return_delay_ms", "arrival_completed_ns", "offer_end_ns"),
                    ("scheduler_inter_offer_ms", "previous_offer_end_ns", "offer_begin_ns"),
                ):
                    self.duration(name, current.get(begin), current.get(end))
                lag = (current["offer_end_ns"] - (current["next_target_ns"] or current["offer_begin_ns"])) / 1e6
                if len(self.scheduler_traces) < self.limit and (self.scheduler_offers % 32 == 0 or lag > 5):
                    self.scheduler_traces.append(current)

        strategy.offer_session, clock.arrive = measured_offer, measured_arrive

    def install(self, runtime, engine):
        self.timeline.update(gc_enabled_at_install=gc.isenabled(), gc_policy_observed_ns=perf_counter_ns())
        prepare, execute, release = runtime.prepare_attempt, runtime.execute_attempt, runtime.release

        async def prepare_attempt(request):
            lane = self.lane.get()
            previous = self.pending.pop(lane, None) if lane is not None else None
            before = perf_counter_ns()
            prepared = await prepare(request)
            self.lane_counts[lane] = self.lane_counts.get(lane, 0) + 1
            # Stagger deterministic lane-local sampling; a global stride can
            # repeatedly select the same subset of round-robin workers.
            sampled = (self.lane_counts[lane] + (lane or 0)) % self.sample_every == 0
            state = {"worker": lane, "turn_id": request.turn.id, "attempt": request.attempt,
                     "sampled": sampled, "previous": previous}
            self.active[id(prepared)] = state
            if lane is not None:
                self.current[lane] = state
            if previous is not None:
                previous.update(next_turn_id=request.turn.id, next_attempt=request.attempt,
                                next_prepare_begin_ns=before, next_prepare_end_ns=perf_counter_ns())
            return prepared

        async def execute_attempt(prepared, signal):
            state = self.active[id(prepared)]
            value = await execute(prepared, signal)
            received = perf_counter_ns()
            previous = state.pop("previous")
            if previous is not None and value.request.started_ns is not None:
                previous["next_sent_ns"] = value.request.started_ns
                if len(self.rows) < self.limit:
                    self.rows.append(previous)
                    for name, begin, end in (
                        ("completion_to_next_send_ms", "native_completed_ns", "next_sent_ns"),
                        ("completion_to_runtime_return_ms", "native_completed_ns", "runtime_returned_ns"),
                        ("runtime_return_to_slot_release_ms", "runtime_returned_ns", "slot_released_ns"),
                        ("slot_to_next_prepare_ms", "slot_released_ns", "next_prepare_begin_ns"),
                        ("next_prepare_ms", "next_prepare_begin_ns", "next_prepare_end_ns"),
                        ("prepared_to_next_send_ms", "next_prepare_end_ns", "next_sent_ns"),
                    ):
                        self.duration(name, previous.get(begin), previous.get(end))
                        if previous["phase"] == "measurement":
                            self.duration("measurement_" + name, previous.get(begin), previous.get(end))
                else:
                    self.dropped += 1
            if state["sampled"] and value.request.response_completed_ns is not None:
                self.completed_samples += 1
                at = value.request.response_completed_ns
                state["phase"] = "warmup" if at < self.result.start else "measurement" if at < self.result.end else "drain"
                state.update(native_completed_ns=at,
                             runtime_returned_ns=received)
                if state["worker"] is not None:
                    self.pending[state["worker"]] = state
            return value

        async def release_attempt(prepared):
            state = self.active.pop(id(prepared), None)
            if state is not None and state["worker"] is not None:
                self.current.pop(state["worker"], None)
            before = perf_counter_ns()
            try:
                settlement = await release(prepared)
                if state is not None and state["sampled"]:
                    if settlement is None:
                        state["resource_release_observed_ns"] = perf_counter_ns()
                    else:
                        settlement.add_done_callback(lambda _: state.update(resource_release_observed_ns=perf_counter_ns()))
                return settlement
            finally:
                if state is not None and state["sampled"]:
                    state.update(release_begin_ns=before, release_returned_ns=perf_counter_ns())
                    # release() may return a settlement future: this is its return,
                    # not a claim that native body settlement has completed.

        close_session = runtime.close_session if hasattr(runtime, "close_session") else None
        if close_session is not None:
            async def observed_close_session(session_id):
                state = self.pending.get(self.lane.get())
                try:
                    return await close_session(session_id)
                finally:
                    if state is not None:
                        state["close_session_returned_ns"] = perf_counter_ns()
            runtime.close_session = observed_close_session
        runtime.prepare_attempt, runtime.execute_attempt, runtime.release = prepare_attempt, execute_attempt, release_attempt
        if engine is not None:
            self.scheduler(engine.strategy)
            admit = engine.strategy.attempts.admit
            wait = engine.metrics.wait_for_headroom

            async def admit_attempt(ticket):
                lease = await admit(ticket)
                lane = self.lane.get()
                completed = lease.completed

                def released():
                    state = self.pending.get(lane)
                    if state is not None:
                        state["slot_released_ns"] = perf_counter_ns()
                    completed()
                lease.completed = released
                return lease

            async def wait_for_results():
                lane = self.lane.get()
                state = self.current.get(lane, {}).get("previous") or self.pending.get(lane)
                before = perf_counter_ns()
                try:
                    return await wait()
                finally:
                    if state is not None:
                        state["result_headroom_wait_ns"] = state.get("result_headroom_wait_ns", 0) + perf_counter_ns() - before

            engine.strategy.attempts.admit = admit_attempt
            engine.metrics.wait_for_headroom = wait_for_results
        return self


def instrument(runtime, result, engine=None):
    return ExecutionProbe(result).install(runtime, engine)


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
