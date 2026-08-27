"""Dataset Plugins: one Plugin per Profile shape + generated corpus."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from perf_benchmark.plugins.catalog import IndependentPluginCatalog


def register(catalog: "IndependentPluginCatalog") -> None:
    from perf_benchmark.plugins.dataset.conversation import (
        register as register_conversation,
    )
    from perf_benchmark.plugins.dataset.field_map import register as register_field_map
    from perf_benchmark.plugins.dataset.generated import register as register_generated
    from perf_benchmark.plugins.dataset.independent import (
        register as register_independent,
    )
    from perf_benchmark.plugins.dataset.openai_messages import (
        register as register_openai_messages,
    )
    from perf_benchmark.plugins.dataset.production_trace import (
        register as register_production_trace,
    )
    from perf_benchmark.plugins.dataset.recipes import register as register_recipes
    from perf_benchmark.plugins.dataset.registry import register as register_profiles
    from perf_benchmark.plugins.dataset.swe import register as register_swe

    register_field_map(catalog)
    register_openai_messages(catalog)
    register_production_trace(catalog)
    register_independent(catalog)
    register_swe(catalog)
    register_conversation(catalog)
    register_recipes(catalog)
    register_profiles(catalog)
    register_generated(catalog)


__all__ = ["register"]
