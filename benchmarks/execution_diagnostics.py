"""Opt-in correlated lifecycle diagnostics, never imported by production runs."""
from contextvars import ContextVar
from time import perf_counter_ns


class ExecutionProbe:
    def __init__(self, result, sample_every=128, limit=4096):
        self.result, self.sample_every, self.limit = result, sample_every, limit
        self.lane = ContextVar("benchmark_worker", default=None)
        self.pending, self.active, self.current = {}, {}, {}
        self.dropped = self.completed_samples = 0
        self.lane_counts = {}
        self.rows = []

    def worker_started(self, index):
        self.lane.set(index)

    def duration(self, name, start, end):
        if start is not None and end is not None:
            self.result.profile_samples.setdefault(name, []).append((end - start) / 1e6)

    def report(self):
        return {"scope": "intrusive sampled diagnostics; not a qualification run",
                "sample_every": self.sample_every, "sample_limit": self.limit,
                "dropped_samples": self.dropped,
                "incomplete_samples": self.completed_samples - len(self.rows) - self.dropped,
                "refill_traces": self.rows}

    def install(self, runtime, engine):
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
