"""Configured overrides for small request body fields, before plugin validation."""

from collections.abc import Mapping
from copy import deepcopy

from perf_benchmark.core.lifecycle import REQUEST_BEFORE_SEND, LifecycleEvent
from perf_benchmark.pipeline.hooks import HookContext, HookRegistry, HookSpec


def _settings_schema(settings: dict) -> dict:
    if set(settings) != {"parameters"} or not isinstance(settings["parameters"], dict):
        raise ValueError("request-parameters requires a parameters object")
    if "messages" in settings["parameters"]:
        raise ValueError("request-parameters cannot replace messages")
    return settings


class RequestParametersHook:
    def __init__(self, settings: dict) -> None:
        self.parameters = deepcopy(settings["parameters"])

    async def handle(
        self, event: LifecycleEvent, payload: object, ctx: HookContext
    ) -> dict[str, object]:
        if event.name != REQUEST_BEFORE_SEND:
            raise ValueError("request-parameters must use request.before_send")
        if not isinstance(payload, Mapping):
            raise TypeError("request.before_send payload must be a mapping")
        return {**payload, "parameters": {**payload["parameters"], **deepcopy(self.parameters)}}


def register(registry: HookRegistry) -> None:
    registry.register(
        HookSpec(
            "request-parameters",
            RequestParametersHook,
            "Override small request body parameters before plugin validation",
            settings_schema=_settings_schema,
        )
    )
