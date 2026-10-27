"""Shared sticky worker affinity for causal sessions.

SPAWN children pin under their own correlation id. FORK children share the
parent entry via ``register_child_routing`` and do not mint one of their own.
A session that stops before its final turn keeps its entry until run end.
"""
from dataclasses import dataclass, field


@dataclass(slots=True)
class _StickyEntry:
    worker_id: str
    root_key: str
    ref_count: int = 1
    parent_final_seen: bool = False
    aliases: set[str] = field(default_factory=set)


@dataclass(slots=True)
class UserSession:
    """Worker-local session kept for one correlation id.

    A turn that lands on a worker creates the copy. Only the worker that
    executes the final turn drops it. A later turn on a different worker
    leaves the earlier copy in place for the rest of the run.
    """

    correlation_id: str


@dataclass(slots=True)
class _Worker:
    worker_id: str
    active_sessions: int = 0
    active_session_ids: set[str] = field(default_factory=set)
    user_sessions: dict[str, UserSession] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class StickyTurn:
    correlation_id: str
    turn_index: int
    num_turns: int
    parent_correlation_id: str | None = None
    branch_mode: str | None = None
    has_forks: bool = False

    def __post_init__(self):
        if not isinstance(self.correlation_id, str) or not self.correlation_id:
            raise ValueError("sticky turn requires a correlation id")
        if type(self.num_turns) is not int or self.num_turns < 1:
            raise ValueError("num_turns must be a positive integer")
        if type(self.turn_index) is not int or not 0 <= self.turn_index < self.num_turns:
            raise ValueError("turn_index is outside this session")
        if self.branch_mode not in {None, "spawn", "fork"}:
            raise ValueError("branch_mode must be spawn, fork, or absent")
        if self.parent_correlation_id is not None and self.branch_mode is None:
            raise ValueError("a child turn needs branch_mode spawn or fork")

    @property
    def final(self) -> bool:
        return self.turn_index + 1 == self.num_turns


class StickyRouter:
    """Assign each causal turn to one worker and remember that choice."""

    def __init__(self, worker_count: int):
        if type(worker_count) is not int or worker_count < 1:
            raise ValueError("sticky routing requires at least one worker")
        self.workers = {f"worker-{index}": _Worker(f"worker-{index}") for index in range(worker_count)}
        self.sticky: dict[str, _StickyEntry] = {}

    def route(self, turn: StickyTurn) -> str:
        """Return the worker for this turn and update sticky ownership."""
        spawned = turn.parent_correlation_id is not None and turn.branch_mode == "spawn"
        own = self.sticky.get(turn.correlation_id) if spawned else None
        if own is not None:
            entry = own
        else:
            key = turn.parent_correlation_id or turn.correlation_id
            entry = self.sticky.get(key)
        pinned = entry.worker_id if entry is not None and entry.worker_id in self.workers else None
        if pinned is not None:
            worker_id = pinned
        else:
            worker_id = min(self.workers, key=lambda name: (self.workers[name].active_sessions, name))
            if (not turn.final or turn.has_forks) and entry is None and turn.parent_correlation_id is None:
                self._mint(turn.correlation_id, worker_id)
            elif entry is not None and entry.worker_id not in self.workers:
                entry.worker_id = worker_id
                load = self.workers[worker_id]
                load.active_sessions += 1
                load.active_session_ids.add(entry.root_key or turn.correlation_id)
        if spawned and own is None and (not turn.final or turn.has_forks):
            self._mint(turn.correlation_id, worker_id)
        if turn.final and (turn.parent_correlation_id is None or spawned):
            # Re-read after mint: a forking final turn creates the entry above.
            owned = self.sticky.get(turn.correlation_id)
            if owned is not None:
                owned.parent_final_seen = True
                owned.ref_count -= 1
                if owned.ref_count <= 0 and not turn.has_forks:
                    self._pop(turn.correlation_id, owned)
                    load = self.workers.get(owned.worker_id)
                    if load is not None:
                        load.active_sessions -= 1
                        load.active_session_ids.discard(owned.root_key or turn.correlation_id)
        load = self.workers[worker_id]
        load.user_sessions.setdefault(turn.correlation_id, UserSession(turn.correlation_id))
        if turn.final and not turn.has_forks:
            load.user_sessions.pop(turn.correlation_id, None)
        return worker_id

    def register_child_routing(self, parent_correlation_id: str, child_correlation_id: str | None = None) -> bool:
        """Keep a FORK parent's entry alive and alias the child onto it.

        Returns false when the parent has no entry. The child then uses
        least-loaded selection and does not create a parent-keyed entry.
        """
        entry = self.sticky.get(parent_correlation_id)
        if entry is None:
            return False
        entry.ref_count += 1
        if child_correlation_id and child_correlation_id not in self.sticky:
            entry.aliases.add(child_correlation_id)
            self.sticky[child_correlation_id] = entry
        return True

    def release_child_routing(self, parent_correlation_id: str) -> None:
        """Drop one FORK hold. The entry pops only after the parent's final turn."""
        entry = self.sticky.get(parent_correlation_id)
        if entry is None:
            return
        entry.ref_count -= 1
        if entry.ref_count <= 0 and entry.parent_final_seen:
            worker_id = entry.worker_id
            root_key = entry.root_key or parent_correlation_id
            self._pop(parent_correlation_id, entry)
            load = self.workers.get(worker_id)
            if load is not None:
                load.active_sessions -= 1
                load.active_session_ids.discard(root_key)
                load.user_sessions.pop(root_key, None)

    def copies(self, correlation_id: str) -> int:
        return sum(correlation_id in worker.user_sessions for worker in self.workers.values())

    def discard(self, correlation_ids: set[str]) -> None:
        """Release routing state when a whole graph ends, including unfinished turns."""
        for key in correlation_ids:
            entry = self.sticky.get(key)
            if entry is not None:
                self._pop(key, entry)
                worker = self.workers.get(entry.worker_id)
                if worker is not None and entry.root_key in worker.active_session_ids:
                    worker.active_session_ids.remove(entry.root_key)
                    worker.active_sessions -= 1
            for worker in self.workers.values():
                worker.user_sessions.pop(key, None)

    def _mint(self, key: str, worker_id: str) -> None:
        self.sticky[key] = _StickyEntry(worker_id, key)
        load = self.workers[worker_id]
        load.active_sessions += 1
        load.active_session_ids.add(key)

    def _pop(self, key: str, entry: _StickyEntry) -> None:
        self.sticky.pop(key, None)
        for alias in (entry.root_key, *tuple(entry.aliases)):
            if alias and self.sticky.get(alias) is entry:
                self.sticky.pop(alias, None)
        entry.aliases.clear()
