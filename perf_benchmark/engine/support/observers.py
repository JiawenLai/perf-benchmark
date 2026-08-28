from __future__ import annotations

import asyncio
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping

from perf_benchmark.core.events import FirstOutputReceived


@dataclass(frozen=True, slots=True)
class ResponseObserverBinding:
    """Engine-local observer descriptor; response observers are not Plugins."""

    name: str
    plugin: str
    version: str
    scope: str
    config: Mapping[str, object]
    criticality: str
    provides: tuple[str, ...]
    factory: object
    order: int = 0
    manifest: MappingProxyType = MappingProxyType({})

    def __post_init__(self) -> None:
        object.__setattr__(self, "config", MappingProxyType(dict(self.config)))

    @property
    def category(self) -> str:
        return self.provides[0]

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "plugin": self.plugin,
            "version": self.version,
            "scope": self.scope,
            "config": dict(self.config),
            "criticality": self.criticality,
            "provides": list(self.provides),
            "manifest": dict(self.manifest),
        }


@dataclass(frozen=True, slots=True)
class ObserverContext:
    publisher: Any
    run_id: str
    trial_id: str
    request_id: str


class FirstOutputEventObserver:
    def __init__(self, context: ObserverContext) -> None:
        self.context = context
        self.task = None

    def on_first_output(self, offset_ns: int) -> None:
        if self.task is None:
            self.task = asyncio.create_task(
                self.context.publisher.publish(
                    self.context.run_id,
                    self.context.trial_id,
                    FirstOutputReceived(self.context.request_id, offset_ns),
                    phase=self.context.publisher.default_phase,
                )
            )

    def on_token(self, _offset_ns: int) -> None:
        pass

    async def finish(self) -> None:
        if self.task is not None:
            await self.task

    async def cancel(self) -> None:
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)


class CompositeResponseObserver:
    def __init__(
        self,
        observers: tuple[Any, ...],
        on_streaming=None,
        on_output_chunk=None,
        on_transport_handoff=None,
    ) -> None:
        self.observers = observers
        self.on_streaming = on_streaming
        self._on_output_chunk = on_output_chunk
        self._on_transport_handoff = on_transport_handoff

    def on_transport_handoff(self) -> None:
        callback, self._on_transport_handoff = self._on_transport_handoff, None
        if callback:
            callback()

    def on_first_output(self, offset_ns: int) -> None:
        if self.on_streaming is not None:
            self.on_streaming()
            self.on_streaming = None
        for observer in self.observers:
            observer.on_first_output(offset_ns)

    def on_token(self, offset_ns: int) -> None:
        for observer in self.observers:
            observer.on_token(offset_ns)

    def on_output_chunk(self, offset_ns: int) -> bool:
        cancellation_selected = (
            self._on_output_chunk is not None and self._on_output_chunk(offset_ns) is True
        )
        for observer in self.observers:
            if callback := getattr(observer, "on_output_chunk", None):
                callback(offset_ns)
        return cancellation_selected

    async def finish(self) -> None:
        if len(self.observers) == 1:
            await self.observers[0].finish()
        elif self.observers:
            await asyncio.gather(*(observer.finish() for observer in self.observers))

    async def cancel(self) -> None:
        if len(self.observers) == 1:
            await self.observers[0].cancel()
        elif self.observers:
            await asyncio.gather(*(observer.cancel() for observer in self.observers))


_RESPONSE_OBSERVER_FACTORIES = {
    "first-output": lambda context: FirstOutputEventObserver(context),
}


def build_response_observer(
    publisher,
    run_id: str,
    trial_id: str,
    request_id: str,
    names: tuple[str, ...] = ("first-output",),
    on_streaming=None,
    on_output_chunk=None,
    on_transport_handoff=None,
    plugins=None,
) -> CompositeResponseObserver:
    context = ObserverContext(publisher, run_id, trial_id, request_id)
    resolved = (
        response_observer_factories(names)
        if plugins is None
        else tuple(plugin.factory for plugin in plugins)
    )
    return CompositeResponseObserver(
        tuple(factory(context) for factory in resolved),
        on_streaming,
        on_output_chunk,
        on_transport_handoff,
    )


def response_observer_bindings(
    names: tuple[str, ...] = ("first-output",),
) -> tuple[ResponseObserverBinding, ...]:
    return tuple(
        ResponseObserverBinding(
            name=name,
            plugin=name,
            version="1",
            scope="execution",
            config={},
            criticality="hot-path",
            provides=("response-observer",),
            factory=factory,
            order=order,
        )
        for order, (name, factory) in enumerate(zip(names, response_observer_factories(names)))
    )


def response_observer_factories(names=("first-output",)):
    result = []
    for name in names:
        try:
            result.append(_RESPONSE_OBSERVER_FACTORIES[name])
        except KeyError:
            raise ValueError(f"unknown response-observer {name!r}") from None
    return tuple(result)


def configured_response_observer_bindings(target) -> tuple[ResponseObserverBinding, ...]:
    return response_observer_bindings(tuple(item.kind for item in target.observers))
