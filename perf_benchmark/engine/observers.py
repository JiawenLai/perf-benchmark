from __future__ import annotations

import asyncio
from dataclasses import dataclass

from perf_benchmark.core.events import FirstOutputReceived
from perf_benchmark.core.plugins import PluginBinding, PluginRegistry


RESPONSE_OBSERVERS = PluginRegistry("response-observer")


@dataclass(frozen=True, slots=True)
class ObserverContext:
    publisher: object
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
        self, observers: tuple[object, ...], on_streaming=None, on_output_chunk=None,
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
            self._on_output_chunk is not None
            and self._on_output_chunk(offset_ns) is True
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


RESPONSE_OBSERVERS.register(
    "first-output",
    lambda context: FirstOutputEventObserver(context),
)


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
    resolved = response_observer_plugins(names) if plugins is None else tuple(plugins)
    return CompositeResponseObserver(
        tuple(plugin.factory(context) for plugin in resolved),
        on_streaming,
        on_output_chunk,
        on_transport_handoff,
    )


def response_observer_bindings(
    names: tuple[str, ...] = ("first-output",),
) -> tuple[PluginBinding, ...]:
    return tuple(
        PluginBinding(
            plugin.category,
            plugin.name,
            plugin.version,
            capabilities=plugin.capabilities,
            order=order,
            criticality="hot-path",
            factory=plugin.factory,
        )
        for order, plugin in enumerate(response_observer_plugins(names))
    )


def response_observer_plugins(names=("first-output",)):
    return tuple(RESPONSE_OBSERVERS.resolve(name) for name in names)


def configured_response_observer_bindings(target) -> tuple[PluginBinding, ...]:
    return response_observer_bindings(tuple(item.kind for item in target.observers))
