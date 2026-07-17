from __future__ import annotations

from dataclasses import dataclass, field

from perf_benchmark.core.models import ChatInput, ConversationTraceRef, Message, Turn
from perf_benchmark.core.runtime import RequestResult


@dataclass(frozen=True, slots=True)
class ZeroThinkTime:
    def delay_ns(self, current: Turn, next_turn: Turn, result: RequestResult) -> int:
        return 0


@dataclass(frozen=True, slots=True)
class FixedThinkTime:
    seconds: float

    def __post_init__(self) -> None:
        if self.seconds < 0:
            raise ValueError("think time must not be negative")

    def delay_ns(self, current: Turn, next_turn: Turn, result: RequestResult) -> int:
        return int(self.seconds * 1e9)


@dataclass(slots=True)
class ContextState:
    messages: list[Message] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class RecordedContextPolicy:
    def build(self, state: ContextState, turn: Turn) -> ChatInput:
        if not isinstance(turn.request.input, ChatInput):
            raise TypeError("session chat requires ChatInput")
        return turn.request.input

    def on_result(self, state: ContextState, turn: Turn, result: RequestResult) -> None:
        pass


@dataclass(frozen=True, slots=True)
class AppendActualOutputPolicy:
    def build(self, state: ContextState, turn: Turn) -> ChatInput:
        if not isinstance(turn.request.input, ChatInput):
            raise TypeError("session chat requires ChatInput")
        state.messages.extend(turn.request.input.messages)
        return ChatInput(
            messages=tuple(state.messages),
            tools=turn.request.input.tools,
            tool_choice=turn.request.input.tool_choice,
        )

    def on_result(self, state: ContextState, turn: Turn, result: RequestResult) -> None:
        state.messages.append(Message("assistant", result.generated_text))


@dataclass(frozen=True, slots=True)
class FixedActiveSessionsController:
    active_sessions: int
    max_in_flight: int
    think_time: ZeroThinkTime | FixedThinkTime
    context: RecordedContextPolicy | AppendActualOutputPolicy

    def __post_init__(self) -> None:
        if self.active_sessions <= 0 or self.max_in_flight <= 0:
            raise ValueError("active_sessions and max_in_flight must be positive")


@dataclass(slots=True)
class SessionRuntime:
    ref: ConversationTraceRef
    session_id: str
    next_ordinal: int = 0
    turns_completed: int = 0
    current_turn: Turn | None = None
    context_state: ContextState = field(default_factory=ContextState)

