"""AgentX snapshot warmup and its single global profiling handoff."""

import asyncio
from dataclasses import dataclass
from time import perf_counter_ns

from perf_benchmark.pipeline.contracts import AttemptPlan, NextTurn, TurnEligibility
from perf_benchmark.pipeline.scheduling.causal import CausalStrategy


@dataclass
class _ReplayGraph:
    sessions: list
    lane: int
    t_star_ns: int
    completed: set


class AgentXStrategy(CausalStrategy):
    def __init__(self, plan, settings, seed, *, cancellation, warmup_requests=10):
        super().__init__(plan, settings, seed)
        if type(warmup_requests) is not int or warmup_requests < 0:
            raise ValueError("warmup_requests must be a nonnegative integer")
        self.snapshot_enabled = plan.graph_replay is not None
        self.profiling_started = asyncio.Event()
        self.profiling_started_ns = None
        self.warmup_completed = False
        self.warmup_in_flight = 0
        self.warmup_primers_completed = 0
        self.warmup_additional_completed = 0
        self._cancellation = cancellation
        self._scale = settings["time_scale"]
        self._states = {}
        self._remaining = {lane: warmup_requests for lane in range(plan.load_profile.max_active_graphs)}
        self._primers = {}
        self._grants = {}
        self._handoffs = {}
        self._pending_origins = {}
        self._changed = asyncio.Event()
        self._sealed = False
        self._origin_ns = None
        self._max_lead_ns = 0
        self._failure = None

    def start_replay(self, origin_ns):
        self._origin_ns = origin_ns
        self.deadline_ns = self.hard_deadline_ns = self.attempts.deadline_ns = None

    def register_graph(self, sessions, lane, initial):
        if lane not in self._remaining:
            raise ValueError("unknown AgentX lane")
        if initial and self._sealed:
            raise RuntimeError("initial AgentX graph registered after sealing")
        graph_id = sessions[0].turns[0].causal.graph_id
        t_stars = {session.metadata.get("snapshot_t_star_ns", 0) for session in sessions}
        if len(t_stars) != 1:
            raise ValueError("one replay graph requires one snapshot time")
        t_star = t_stars.pop()
        if type(t_star) is not int or t_star < 0:
            raise ValueError("snapshot time must be a nonnegative integer")
        self._states[graph_id] = _ReplayGraph(sessions, lane, t_star, set())
        if initial and self.snapshot_enabled:
            for session in sessions:
                for turn in session.turns:
                    if turn.metadata.get("snapshot_primer"):
                        node = turn.causal
                        lead = t_star - (node.not_before_ns - node.root_ns)
                        if lead < 0:
                            raise ValueError("snapshot primer must precede its snapshot")
                        self._primers[turn.id] = lead
                        self._max_lead_ns = max(self._max_lead_ns, lead)
        self._changed.set()

    def seal_initial(self):
        if self._sealed or self._origin_ns is None:
            raise RuntimeError("AgentX initial graphs must be sealed once after start")
        self._sealed = True
        self._origin_ns = perf_counter_ns()
        self._maybe_start_profiling()
        self._changed.set()

    def open_graph(self, sessions, origin_ns, scale):
        graph = super().open_graph(sessions, origin_ns, scale)
        graph_id = sessions[0].turns[0].causal.graph_id
        pending = self._pending_origins.pop(graph_id, None)
        if pending is not None:
            graph.origin_ns = pending
        return graph

    def _maybe_start_profiling(self):
        if (not self._sealed or self.profiling_started.is_set() or self._failure is not None
                or self._cancellation.is_cancelled()):
            return
        if self.snapshot_enabled and (self._primers or any(self._remaining.values()) or self.warmup_in_flight):
            return
        origin = perf_counter_ns() if self.snapshot_enabled else self._origin_ns
        if self.snapshot_enabled:
            self._prepare_handoff(origin)
        self.warmup_completed = self.snapshot_enabled
        self.profiling_started_ns = origin
        self.start_clock(origin)
        self.profiling_started.set()
        self._changed.set()

    def _prepare_handoff(self, origin):
        candidates, dispatchable = [], []
        for graph_id, state in self._states.items():
            graph = self.graphs.get(graph_id)
            completed_sources = {turn.metadata["source_node_id"]
                                 for session in state.sessions for turn in session.turns
                                 if turn.causal.node_id in state.completed and "source_node_id" in turn.metadata}
            for session in state.sessions:
                turn = next((turn for turn in session.turns if turn.causal.node_id not in state.completed), None)
                if turn is None:
                    continue
                node = turn.causal
                ready = all(graph is not None and graph.events.get((edge.node_id, edge.event)) is not None
                            for edge in node.dependencies)
                active = (any(item.causal.node_id in state.completed for item in session.turns)
                          or "snapshot_resume_offset_ns" in turn.metadata
                          or turn.metadata.get("source_spawn_node_id") in completed_sources
                          or turn.metadata.get("parent_correlation_id") is None or ready)
                if not active:
                    continue
                offset = node.not_before_ns - node.root_ns - state.t_star_ns
                candidates.append((turn.id, offset))
                if ready:
                    dispatchable.append(offset)
        shift = min(dispatchable, default=0)
        self._handoffs = {turn_id: origin + round(max(0, offset - shift) / self._scale)
                          for turn_id, offset in candidates}
        for graph_id, state in self._states.items():
            shifted = origin - round((state.t_star_ns + shift) / self._scale)
            graph = self.graphs.get(graph_id)
            if graph is not None:
                graph.origin_ns = shifted
            else:
                self._pending_origins[graph_id] = shifted

    def _grant(self, turn, *, primer=False):
        self._grants[turn.id] = ("warmup", primer)
        self.warmup_in_flight += 1

    async def _wait_warmup_dependencies(self, turn):
        waiting = asyncio.create_task(self._wait_graph(turn, ignore_delays=True))
        handoff = asyncio.create_task(self.profiling_started.wait())
        try:
            done, _ = await asyncio.wait((waiting, handoff), return_when=asyncio.FIRST_COMPLETED)
            return None if handoff in done else await waiting
        finally:
            for task in (waiting, handoff):
                if not task.done():
                    task.cancel()
            await asyncio.gather(waiting, handoff, return_exceptions=True)

    async def wait_turn(self, turn):
        state = self._states[turn.causal.graph_id]
        while True:
            self._changed.clear()
            if self._failure is not None:
                raise self._failure
            if self._cancellation.is_cancelled():
                return TurnEligibility(reason=self._cancellation.reason)
            if not self._sealed:
                await self._changed.wait()
                continue
            if self.profiling_started.is_set():
                target = self._handoffs.pop(turn.id, None)
                options = ({"target_ns_override": target, "ignore_delay_nodes": state.completed}
                           if target is not None else {})
                return await self._wait_graph(turn, **options)
            if turn.id in self._primers:
                target = self._origin_ns + round((self._max_lead_ns - self._primers[turn.id]) / self._scale)
                await asyncio.sleep(max(0, (target - perf_counter_ns()) / 1e9))
                if self._failure is not None:
                    raise self._failure
                if self._cancellation.is_cancelled():
                    return TurnEligibility(reason=self._cancellation.reason)
                self._grant(turn, primer=True)
                return TurnEligibility(target)
            if not self._primers and self._remaining[state.lane]:
                eligible = await self._wait_warmup_dependencies(turn)
                if eligible is None:
                    continue
                if eligible.reason:
                    return eligible
                # Several branches share a lane. Reserve after dependency waiting,
                # without another await, so the per-lane quota cannot overshoot.
                if (self._failure is not None or self._cancellation.is_cancelled()
                        or self.profiling_started.is_set() or not self._remaining[state.lane]):
                    continue
                self._remaining[state.lane] -= 1
                self._grant(turn)
                return eligible
            await self._changed.wait()

    def plan_attempt(self, turn, attempt, *, session_ordinal):
        phase, primer = self._grants.get(turn.id, ("profiling", False))
        return AttemptPlan(phase=phase, output_tokens=1 if phase == "warmup" and not primer else None)

    async def run_turn(self, turn, control):
        result = await super().run_turn(turn, control)
        if result is None and turn.id in self._grants and not self._cancellation.is_cancelled():
            if self.attempts.failure is not None:
                raise self.attempts.failure
            self._failure = RuntimeError("AgentX warmup stopped before completing a request")
            self._changed.set()
            raise self._failure
        return result

    def next_turn(self, turn, result):
        grant = self._grants.pop(turn.id, None)
        if grant is None:
            return super().next_turn(turn, result)
        self.warmup_in_flight -= 1
        if result.status != "succeeded":
            if self._cancellation.is_cancelled():
                return NextTurn(False, cancel_reason=self._cancellation.reason)
            self._failure = RuntimeError(f"AgentX warmup request {turn.id} {result.status}")
            self._changed.set()
            raise self._failure
        outcome = super().next_turn(turn, result)
        self._states[turn.causal.graph_id].completed.add(turn.causal.node_id)
        if grant[1]:
            del self._primers[turn.id]
            self.warmup_primers_completed += 1
        else:
            self.warmup_additional_completed += 1
        self._maybe_start_profiling()
        self._changed.set()
        return outcome

    def forget_graph(self, graph_id):
        state = self._states.pop(graph_id)
        self._pending_origins.pop(graph_id, None)
        for session in state.sessions:
            for turn in session.turns:
                if self._grants.pop(turn.id, None) is not None:
                    self.warmup_in_flight -= 1
                self._handoffs.pop(turn.id, None)
        super().forget_graph(graph_id)
