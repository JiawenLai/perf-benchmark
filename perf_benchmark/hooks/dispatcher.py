from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
from time import perf_counter_ns
from types import MappingProxyType
from typing import Any, Mapping

from perf_benchmark.core.errors import HookExecutionError
from perf_benchmark.core.lifecycle import HANDLER_FAILED, INTERCEPTOR_EVENTS, LifecycleEvent, utc_now
from perf_benchmark.core.models import Run
from perf_benchmark.hooks.contracts import HookContext, LifecycleHook
from perf_benchmark.hooks.registry import HookRegistry

logger = logging.getLogger("perf_benchmark.hooks.dispatcher")


@dataclass(frozen=True, slots=True)
class _Binding:
    name: str
    mode: str
    hook: LifecycleHook


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, set):
        return frozenset(_freeze(item) for item in value)
    return value


class EventDispatcher:
    def __init__(self, run: Run, registry: HookRegistry, value: Any, context: HookContext) -> None:
        self._run = run
        self._context = context
        self._bindings = self._create_bindings(registry, value)
        self._tasks: dict[str, list[asyncio.Task[None]]] = {}

    @staticmethod
    def _create_bindings(registry: HookRegistry, value: Any) -> dict[str, tuple[_Binding, ...]]:
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise TypeError("hooks must be an object")
        events = value.get("events", {})
        if not isinstance(events, dict):
            raise TypeError("hooks.events must be an object")
        resolved: dict[str, tuple[_Binding, ...]] = {}
        for event_name, items in events.items():
            if not isinstance(event_name, str) or not isinstance(items, list):
                raise TypeError("hooks.events values must be lists")
            bindings: list[_Binding] = []
            for index, item in enumerate(items):
                if not isinstance(item, dict) or not item.get("hook"):
                    raise ValueError(f"hooks.events.{event_name}[{index}].hook is required")
                settings = item.get("settings", {})
                if not isinstance(settings, dict):
                    raise TypeError(f"hooks.events.{event_name}[{index}].settings must be an object")
                default_mode = "inline" if event_name in INTERCEPTOR_EVENTS else "background"
                mode = str(item.get("mode", default_mode))
                if mode not in {"inline", "background"}:
                    raise ValueError(f"unknown hook mode: {mode}")
                if event_name in INTERCEPTOR_EVENTS and mode != "inline":
                    raise ValueError(f"interceptor event {event_name} must be inline")
                name = str(item["hook"])
                bindings.append(_Binding(name, mode, registry.create(name, settings)))
            resolved[event_name] = tuple(bindings)
        return resolved

    async def emit(
        self,
        name: str,
        payload: object | None = None,
        *,
        stage: str | None = None,
        trial_id: str | None = None,
        session_id: str | None = None,
        turn_id: str | None = None,
        attempt: int | None = None,
        data: Mapping[str, Any] | None = None,
        at_ns: int | None = None,
    ) -> object | None:
        event = LifecycleEvent(
            name=name,
            at=utc_now(),
            at_ns=at_ns if at_ns is not None else perf_counter_ns(),
            run_id=self._run.id,
            stage=stage,
            trial_id=trial_id,
            session_id=session_id,
            turn_id=turn_id,
            attempt=attempt,
            data=_freeze(dict(data or {})),
        )
        self._run.events.append(event.to_dict())
        logger.debug(
            "event=%s run_id=%s stage=%s trial_id=%s session_id=%s turn_id=%s attempt=%s data=%s",
            name, self._run.id, stage, trial_id, session_id, turn_id, attempt, dict(event.data),
        )
        bindings = self._bindings.get(name, ())
        if not bindings:
            return payload
        value = payload
        fact_payload = _freeze(event.to_dict() if payload is None else payload)
        for binding in bindings:
            if binding.mode == "inline":
                result = await self._invoke(
                    binding,
                    event,
                    value if name in INTERCEPTOR_EVENTS else fact_payload,
                )
                if name in INTERCEPTOR_EVENTS and result is not None:
                    value = result
            else:
                task = asyncio.create_task(self._invoke(binding, event, fact_payload))
                self._tasks.setdefault(stage or "run", []).append(task)
        return value

    async def _invoke(self, binding: _Binding, event: LifecycleEvent, payload: object) -> object | None:
        logger.debug("hook started hook=%s event=%s run_id=%s", binding.name, event.name, event.run_id)
        try:
            result = await binding.hook.handle(event, payload, self._context.for_stage(event.stage))
        except Exception as exc:
            self._record_handler_failure(binding.name, event, exc)
            raise HookExecutionError(binding.name, event.name, str(exc)) from exc
        logger.debug("hook completed hook=%s event=%s run_id=%s", binding.name, event.name, event.run_id)
        return result

    def _record_handler_failure(self, hook_name: str, source: LifecycleEvent, error: Exception) -> None:
        failure = LifecycleEvent(
            name=HANDLER_FAILED,
            at=utc_now(),
            at_ns=perf_counter_ns(),
            run_id=self._run.id,
            stage=source.stage,
            trial_id=source.trial_id,
            session_id=source.session_id,
            turn_id=source.turn_id,
            attempt=source.attempt,
            data=_freeze({
                "hook": hook_name,
                "event": source.name,
                "error": f"{type(error).__name__}: {error}",
            }),
        )
        self._run.events.append(failure.to_dict())
        logger.exception("hook failed hook=%s event=%s run_id=%s", hook_name, source.name, source.run_id)

    async def barrier(self, stage: str | None) -> None:
        tasks = self._tasks.pop(stage or "run", [])
        if not tasks:
            return
        results = await asyncio.gather(*tasks, return_exceptions=True)
        error = next((item for item in results if isinstance(item, BaseException)), None)
        if error is not None:
            raise error


__all__ = ["EventDispatcher"]
