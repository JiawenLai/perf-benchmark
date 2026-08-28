"""Dataset Plugins: one Python package per dataset identity."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from perf_benchmark.plugins.catalog import IndependentPluginCatalog
    from perf_benchmark.plugins.dataset.base import DatasetPlugin


def plugins() -> tuple["DatasetPlugin", ...]:
    """Return every in-tree Dataset Plugin instance (one package each)."""

    from perf_benchmark.plugins.dataset.alpaca import PLUGIN as alpaca
    from perf_benchmark.plugins.dataset.field_map import PLUGIN as field_map
    from perf_benchmark.plugins.dataset.generated import PLUGIN as generated
    from perf_benchmark.plugins.dataset.gsm8k import PLUGIN as gsm8k
    from perf_benchmark.plugins.dataset.humaneval import PLUGIN as humaneval
    from perf_benchmark.plugins.dataset.longalpaca import PLUGIN as longalpaca
    from perf_benchmark.plugins.dataset.longbench_v1 import PLUGIN as longbench_v1
    from perf_benchmark.plugins.dataset.loogle import PLUGIN as loogle
    from perf_benchmark.plugins.dataset.math500 import PLUGIN as math500
    from perf_benchmark.plugins.dataset.mbpp import PLUGIN as mbpp
    from perf_benchmark.plugins.dataset.mt_bench import PLUGIN as mt_bench
    from perf_benchmark.plugins.dataset.openai_audio import PLUGIN as openai_audio
    from perf_benchmark.plugins.dataset.openai_completions import PLUGIN as openai_completions
    from perf_benchmark.plugins.dataset.openai_conversation import (
        PLUGIN as openai_conversation,
    )
    from perf_benchmark.plugins.dataset.openai_embeddings import PLUGIN as openai_embeddings
    from perf_benchmark.plugins.dataset.openai_messages import PLUGIN as openai_messages
    from perf_benchmark.plugins.dataset.openai_rerank import PLUGIN as openai_rerank
    from perf_benchmark.plugins.dataset.openqa import PLUGIN as openqa
    from perf_benchmark.plugins.dataset.production_trace import PLUGIN as production_trace
    from perf_benchmark.plugins.dataset.sharegpt_multi import PLUGIN as sharegpt_multi
    from perf_benchmark.plugins.dataset.sharegpt_single import PLUGIN as sharegpt_single
    from perf_benchmark.plugins.dataset.swe import PLUGIN as swe

    return (
        openai_messages,
        openai_completions,
        openai_embeddings,
        openai_rerank,
        openai_audio,
        production_trace,
        field_map,
        swe,
        sharegpt_multi,
        mt_bench,
        loogle,
        openai_conversation,
        alpaca,
        gsm8k,
        humaneval,
        longalpaca,
        longbench_v1,
        mbpp,
        math500,
        openqa,
        sharegpt_single,
        generated,
    )


def register(catalog: "IndependentPluginCatalog") -> None:
    for plugin in plugins():
        plugin.register(catalog)


__all__ = ["plugins", "register"]
