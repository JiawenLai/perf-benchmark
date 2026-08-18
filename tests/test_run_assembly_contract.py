from __future__ import annotations

from typing import Literal

import pytest
from pydantic import BaseModel, ValidationError

from perf_benchmark.application.assembly import ComponentGraph, PluginCatalog, Slot
from perf_benchmark.config.models import StrictModel
from perf_benchmark.core.plugins import PluginRegistry


class ReaderConfig(StrictModel):
    kind: Literal["jsonl"] = "jsonl"
    encoding: Literal["utf-8"] = "utf-8"


class MiddlewareConfig(StrictModel):
    kind: Literal["tag"] = "tag"
    value: str


def _catalog(*, freeze: bool = True) -> PluginCatalog:
    readers = PluginRegistry("dataset-reader")
    readers.register("jsonl", lambda config: config, version="2")
    middlewares = PluginRegistry("request-middleware")
    middlewares.register("tag", lambda config: config, version="3")
    catalog = PluginCatalog()
    catalog.register(
        Slot(
            "dataset-reader",
            ("dataset", "reader"),
            readers,
            {"jsonl": ReaderConfig},
            minimum=1,
            maximum=1,
        )
    )
    catalog.register(
        Slot(
            "request-middleware",
            ("target", "middlewares"),
            middlewares,
            {"tag": MiddlewareConfig},
            minimum=0,
            maximum=None,
        )
    )
    if freeze:
        catalog.freeze()
    return catalog


def test_catalog_resolves_strict_ordered_bindings_into_frozen_graph() -> None:
    catalog = _catalog()
    graph = catalog.resolve(
        {
            "dataset": {
                "reader": {"kind": "jsonl"},
            },
            "target": {
                "middlewares": [
                    {"kind": "tag", "value": "first"},
                    {"kind": "tag", "value": "second"},
                ],
            },
        }
    )

    assert isinstance(graph, ComponentGraph)
    assert graph.plugin("dataset-reader").name == "jsonl"
    assert [item.config["value"] for item in graph.plugins("request-middleware")] == [
        "first",
        "second",
    ]
    assert graph.manifest() == [
        {
            "slot": "dataset-reader",
            "plugin": "jsonl",
            "version": "2",
            "config": {"encoding": "utf-8"},
            "capabilities": {},
            "order": 0,
            "criticality": "required",
        },
        {
            "slot": "request-middleware",
            "plugin": "tag",
            "version": "3",
            "config": {"value": "first"},
            "capabilities": {},
            "order": 1,
            "criticality": "required",
        },
        {
            "slot": "request-middleware",
            "plugin": "tag",
            "version": "3",
            "config": {"value": "second"},
            "capabilities": {},
            "order": 2,
            "criticality": "required",
        },
    ]
    assert graph.manifest_hash() == catalog.resolve(
        {
            "dataset": {
                "reader": {"kind": "jsonl"},
            },
            "target": {
                "middlewares": [
                    {"kind": "tag", "value": "first"},
                    {"kind": "tag", "value": "second"},
                ],
            },
        }
    ).manifest_hash()
    with pytest.raises(TypeError):
        graph.bindings[1].config["value"] = "changed"


def test_catalog_rejects_invalid_cardinality_plugin_and_config() -> None:
    catalog = _catalog()
    with pytest.raises(ValueError, match="dataset-reader.*at least 1"):
        catalog.resolve({})
    with pytest.raises(ValueError, match="dataset.reader.*single-binding.*YAML mapping"):
        catalog.resolve(
            {
                "dataset": {"reader": [{"kind": "jsonl"}]}
            }
        )
    with pytest.raises(ValueError, match="target.middlewares.*multi-binding.*array"):
        catalog.resolve(
            {
                "dataset": {"reader": {"kind": "jsonl"}},
                "target": {"middlewares": {"kind": "tag", "value": "one"}},
            }
        )
    with pytest.raises(ValueError, match="unknown dataset-reader plugin"):
        catalog.resolve({"dataset": {"reader": {"kind": "json"}}})
    with pytest.raises(ValidationError, match="extra_forbidden"):
        catalog.resolve(
            {"dataset": {"reader": {"kind": "jsonl", "unexpected": True}}}
        )
    with pytest.raises(ValueError, match="unknown config path.*dataset.unknown"):
        catalog.resolve(
            {
                "dataset": {
                    "reader": {"kind": "jsonl"},
                    "unknown": {"kind": "anything"},
                }
            }
        )


def test_slot_rejects_config_models_that_are_not_strict() -> None:
    class LooseConfig(BaseModel):
        kind: Literal["loose"] = "loose"

    registry = PluginRegistry("loose")
    registry.register("loose", lambda config: config)
    with pytest.raises(ValueError, match="loose.*extra='forbid'"):
        Slot("loose", ("loose",), registry, {"loose": LooseConfig})


def test_catalog_and_graph_are_frozen_after_resolution() -> None:
    catalog = _catalog()
    graph = catalog.resolve({"dataset": {"reader": {"kind": "jsonl"}}})

    with pytest.raises(RuntimeError, match="catalog is frozen"):
        catalog.register(
            Slot(
                "other",
                ("other",),
                PluginRegistry("other"),
                {},
                minimum=0,
                maximum=1,
            )
        )
    with pytest.raises(RuntimeError, match="registry is frozen"):
        catalog.slot("dataset-reader").registry.register("other", lambda: None)
    with pytest.raises(AttributeError):
        catalog.slot("dataset-reader").registry.category = "changed"
    assert not hasattr(graph.slots[0], "registry")
    with pytest.raises(ValueError, match="unknown Slot"):
        graph.plugins("unknown")


def test_catalog_must_be_frozen_after_bootstrap_before_resolution() -> None:
    catalog = _catalog(freeze=False)
    with pytest.raises(RuntimeError, match="freeze.*before resolving"):
        catalog.resolve({"dataset": {"reader": {"kind": "jsonl"}}})


@pytest.mark.parametrize(
    ("config_path", "message"),
    [
        (("dataset", "reader"), "duplicate config path.*dataset.reader"),
        (("dataset",), "config path conflict.*dataset.reader.*dataset"),
        (("dataset", "reader", "options"), "config path conflict.*dataset.reader.*options"),
    ],
)
def test_catalog_rejects_ambiguous_slot_config_paths(
    config_path: tuple[str, ...], message: str
) -> None:
    catalog = _catalog(freeze=False)
    registry = PluginRegistry("other")

    with pytest.raises(ValueError, match=message):
        catalog.register(
            Slot(
                "other",
                config_path,
                registry,
                {},
                minimum=0,
                maximum=1,
            )
        )
