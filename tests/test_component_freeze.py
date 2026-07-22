from __future__ import annotations

from types import MappingProxyType

from perf_benchmark.application import _ACTIVE_SESSION_LIMITS, _CLIENTS, _EVENT_SUBSCRIBERS
from perf_benchmark.application.controllers import (
    _ADMISSION,
    _CONTEXT,
    _CONTROLLERS,
    _THINK_TIME,
)
from perf_benchmark.application.tuner import SEARCH_CANDIDATES
from perf_benchmark.datasets.recipes import DATASET_RECIPES
from perf_benchmark.engine.load_engine import _CONTROLLER_ROUTES
from perf_benchmark.results.quality import OPERATORS


def test_builtin_component_categories_are_frozen_before_run() -> None:
    mappings = (
        _CLIENTS,
        _EVENT_SUBSCRIBERS,
        _ACTIVE_SESSION_LIMITS,
        _ADMISSION,
        _CONTEXT,
        _CONTROLLERS,
        _THINK_TIME,
        OPERATORS,
        SEARCH_CANDIDATES,
        DATASET_RECIPES,
        _CONTROLLER_ROUTES,
    )

    assert all(isinstance(mapping, MappingProxyType) for mapping in mappings)
