"""Prepare separately configured warmup inputs without creating another Run."""

import asyncio
from collections.abc import Mapping
from contextlib import AsyncExitStack

from perf_benchmark.core.models import freeze_snapshot, thaw_snapshot
from perf_benchmark.pipeline.context import LoaderContext, NormalizationContext, SelectorContext
from perf_benchmark.pipeline.preparation.cache import in_worker
from perf_benchmark.pipeline.preparation.datasets import LoaderHost
from perf_benchmark.pipeline.preparation.payloads import BlobStore
from perf_benchmark.pipeline.preparation.streaming import NormalizationHost, PreparedCorpus, SelectorHost
from perf_benchmark.pipeline.resources import finish_task, own
from perf_benchmark.plugins import create_registry


_STAGES = ("loader", "normalization", "selector")


def validate_dataset(value):
    if not isinstance(value, Mapping) or set(value) != set(_STAGES):
        raise ValueError("cache_warmup.dataset requires loader, normalization and selector")
    registry = create_registry()
    for stage in _STAGES:
        binding = value[stage]
        if (not isinstance(binding, Mapping) or set(binding) - {"plugin", "settings"}
                or not isinstance(binding.get("plugin"), str)
                or not isinstance(binding.get("settings", {}), Mapping)):
            raise ValueError(f"invalid cache_warmup.dataset {stage} binding")
        registry.bind(stage, binding["plugin"], dict(binding.get("settings", {})))
    return freeze_snapshot(value)


class _PreparationEvents:
    async def emit(self, *_args, **_kwargs):
        # These are preparation inputs, not another set of formal Stage events.
        return None


async def prepare_dataset(settings, base_dir, cancellation, seed):
    config = thaw_snapshot(settings)
    registry = create_registry()
    plugins = {stage: registry.bind(stage, config[stage]["plugin"],
                                   config[stage].get("settings", {})).plugin for stage in _STAGES}
    events, payloads = _PreparationEvents(), BlobStore()

    async def load():
        async with AsyncExitStack() as resources:
            if cancellation.is_cancelled():
                raise asyncio.CancelledError
            source = await LoaderHost(plugins["loader"], events=events).open(LoaderContext(base_dir, cancellation))
            own(resources, source.close)
            normalized = NormalizationHost(plugins["normalization"], payloads=payloads, events=events).transform(
                source, NormalizationContext(base_dir, cancellation, seed))
            own(resources, normalized.aclose)
            selected = await SelectorHost(plugins["selector"], events=events).select(
                normalized, SelectorContext(cancellation))
            if cancellation.is_cancelled():
                raise asyncio.CancelledError
            await in_worker(payloads.seal)
            return await PreparedCorpus.from_selected(payloads, selected)

    try:
        # Join Loader/Normalization threads before releasing their source and payloads.
        return await finish_task(asyncio.create_task(load()))
    except BaseException:
        payloads.close()
        raise
