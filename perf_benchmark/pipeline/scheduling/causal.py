"""Shared causal graph execution, timing and per-session routing."""
import asyncio
from time import perf_counter_ns

from perf_benchmark.pipeline.contracts import GraphCoverage, NextTurn, SessionAdmission, TurnEligibility
from perf_benchmark.pipeline.scheduling.mechanics import StandardTurnStrategy, parse_common_settings
from perf_benchmark.pipeline.scheduling.sticky import StickyRouter, StickyTurn


class Graph:
    def __init__(self, sessions, origin_ns, scale):
        self.sessions, self.origin_ns, self.scale = sessions, origin_ns, scale
        self.nodes = {turn.causal.node_id: turn.causal for session in sessions for turn in session.turns}
        self.turn_positions = {turn.id: (session, index) for session in sessions for index, turn in enumerate(session.turns)}
        self.events, self.changed = {}, asyncio.Event()
        self.start_sources = {edge.node_id for node in self.nodes.values() for edge in node.dependencies if edge.event == "started"}
        self.blocked = set()

    def publish(self, node, event, at):
        key = (node, event)
        if key in self.events and self.events[key] != at:
            raise RuntimeError("causal event published twice with different facts")
        self.events[key] = at
        self.changed.set()

    async def wait(self, node, *, target_ns_override=None, ignore_delays=False,
                   delay_floor_ns=None, ignore_delay_nodes=frozenset()):
        entered = perf_counter_ns()
        while True:
            self.changed.clear()
            if any((edge.node_id, edge.event) in self.events and self.events[edge.node_id, edge.event] is None for edge in node.dependencies):
                self.blocked.add(node.node_id)
                return TurnEligibility(reason="dependency_unsatisfied")
            if all((edge.node_id, edge.event) in self.events for edge in node.dependencies):
                break
            await self.changed.wait()
        source_floor = not node.dependencies or any(edge.delay_ns is None for edge in node.dependencies)
        target = (target_ns_override if target_ns_override is not None else 0 if ignore_delays else
                  self.origin_ns + (round((node.not_before_ns-node.root_ns)/self.scale) if source_floor else 0))
        readiness = []
        for edge in node.dependencies:
            at = self.events[edge.node_id, edge.event]
            readiness.append(at)
            if ignore_delays or edge.node_id in ignore_delay_nodes:
                target = max(target, at)
            else:
                anchor = max(at, delay_floor_ns) if delay_floor_ns is not None else at
                target = max(target, anchor + round(edge.delay_ns/self.scale) if edge.delay_ns is not None else anchor)
        dependency_ready = max(entered, *readiness) if readiness else None
        await asyncio.sleep(max(0, (target-perf_counter_ns())/1e9))
        return TurnEligibility(target, dependency_ready)

    def finish_branch(self, session):
        for turn in session.turns:
            node = turn.causal.node_id
            for event in ("started", "completed"):
                if (node, event) not in self.events:
                    self.publish(node, event, None)

    def coverage(self, reason):
        first = next(iter(self.nodes.values()))
        completed = sum(self.events.get((node, "completed")) is not None for node in self.nodes)
        started = sum(self.events.get((node, "started")) is not None for node in self.nodes)
        return GraphCoverage(first.graph_id, len(self.nodes), started, completed,
                             len(self.nodes)-completed, reason if completed < len(self.nodes) else None)


class CausalStrategy(StandardTurnStrategy):
    def __init__(self, plan, settings, seed):
        common = parse_common_settings({}, allowed=set())
        super().__init__(common, plan, perf_counter_ns(), seed=seed, reuse_session_arrival=True)
        self.graphs = {}
        self.router = StickyRouter(settings["max_concurrency"])
        self._fork_holds = set()

    def forget_graph(self, graph_id):
        graph = self.graphs.pop(graph_id)
        self.router.discard({str(turn.metadata.get("correlation_id") or session.id)
                             for session in graph.sessions for turn in session.turns})

    def open_graph(self, sessions, origin_ns, scale):
        graph = Graph(sessions, origin_ns, scale)
        self.graphs[sessions[0].turns[0].causal.graph_id] = graph
        return graph

    async def wait_turn(self, turn):
        return await self._wait_graph(turn)

    async def _wait_graph(self, turn, **options):
        wait = self.graphs[turn.causal.graph_id].wait(turn.causal, **options)
        if self.deadline_ns is None:
            return await wait
        try:
            async with asyncio.timeout(max(0, (self.deadline_ns - perf_counter_ns()) / 1e9)):
                return await wait
        except TimeoutError:
            return TurnEligibility(reason=self.deadline_reason)

    async def run_turn(self, turn, control):
        graph, node = self.graphs[turn.causal.graph_id], turn.causal.node_id
        self._hold_fork(turn)
        self.router.route(self._sticky_turn(turn))
        if node in graph.start_sources:
            control.observe_started(lambda at: graph.publish(node, "started", at))
        return await control.send()

    def release_fork(self, session):
        """Release a FORK hold once, after the child branch leaves the scheduler."""
        meta = session.turns[0].metadata if session.turns else {}
        if meta.get("branch_mode") != "fork":
            return
        parent = meta.get("parent_correlation_id")
        child = str(meta.get("correlation_id") or session.id)
        if (parent, child) not in self._fork_holds:
            return
        self._fork_holds.remove((parent, child))
        self.router.release_child_routing(parent)

    def _hold_fork(self, turn):
        meta = turn.metadata
        if meta.get("branch_mode") != "fork":
            return
        parent = meta.get("parent_correlation_id")
        child = str(meta.get("correlation_id") or turn.session_id)
        key = (parent, child)
        if key not in self._fork_holds and self.router.register_child_routing(str(parent), child):
            self._fork_holds.add(key)

    def _sticky_turn(self, turn):
        graph = self.graphs[turn.causal.graph_id]
        session, index = graph.turn_positions[turn.id]
        meta = turn.metadata
        parent = meta.get("parent_correlation_id")
        mode = meta.get("branch_mode")
        return StickyTurn(
            str(meta.get("correlation_id") or session.id),
            index,
            len(session.turns),
            str(parent) if parent is not None else None,
            str(mode) if mode is not None else None,
            bool(meta.get("has_forks")),
        )

    def next_turn(self, turn, result):
        graph, node = self.graphs[turn.causal.graph_id], turn.causal.node_id
        if (node, "started") not in graph.events:
            graph.publish(node, "started", result.request.started_ns)
        graph.publish(node, "completed", result.request.response_completed_ns or perf_counter_ns())
        return NextTurn(True)


async def run_graph(runner, strategy, sessions, origin_ns, scale, cancellation, finished):
    """Own graph registration, branch completion and teardown for both replay modes."""
    graph = strategy.open_graph(sessions, origin_ns, scale)
    key = sessions[0].turns[0].causal.graph_id

    async def branch(session):
        try:
            await runner.run(session, SessionAdmission(origin_ns, perf_counter_ns()))
        finally:
            strategy.release_fork(session)
            graph.finish_branch(session)

    try:
        async with asyncio.TaskGroup() as group:
            for session in sessions:
                group.create_task(branch(session))
    finally:
        reason = (cancellation.reason if cancellation.is_cancelled() else
                  "attempt_pending_overflow" if strategy.attempts.failure is not None else
                  strategy.deadline_reason if strategy.deadline_ns is not None and perf_counter_ns() >= strategy.deadline_ns
                  else "dependency_unsatisfied")
        finished(graph.coverage(reason), sum(session.status != "pending" for session in sessions))
        strategy.forget_graph(key)
