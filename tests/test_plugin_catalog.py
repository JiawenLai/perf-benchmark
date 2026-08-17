from __future__ import annotations

import pytest
from pydantic import BaseModel, ConfigDict

from perf_benchmark.application.assembly import PluginCatalog, Slot
from perf_benchmark.core.plugins import PluginManifest, PluginRegistry


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str


def _catalog(manifest: PluginManifest) -> PluginCatalog:
    registry = PluginRegistry("example")
    registry.register("sample", lambda: None, version=manifest.version, manifest=manifest)
    catalog = PluginCatalog()
    catalog.register(Slot("example", ("example",), registry, {"sample": Config}))
    return catalog


def test_catalog_requires_manifest_plugin_to_be_allowlisted_before_freeze() -> None:
    catalog = _catalog(
        PluginManifest(
            plugin_id="sample",
            version="1",
            provides=("example/v1",),
            content_digest="sha256:abc",
        )
    )
    with pytest.raises(ValueError, match="not allowlisted"):
        catalog.freeze()


def test_catalog_pins_digest_and_exposes_deterministic_installed_metadata() -> None:
    catalog = _catalog(
        PluginManifest(
            plugin_id="sample",
            version="1",
            provides=("example/v1",),
            content_digest="sha256:abc",
        )
    )
    catalog.allowlist("example", "sample", "1", content_digest="sha256:abc")
    assert catalog.installed()[0]["allowlisted"] is True
    assert catalog.installed()[0]["manifest"]["plugin_id"] == "sample"
    catalog.freeze()
    with pytest.raises(RuntimeError, match="frozen"):
        catalog.allowlist("example", "sample", "1")


def test_catalog_rejects_remote_manifest_source() -> None:
    catalog = _catalog(
        PluginManifest(
            plugin_id="sample",
            version="1",
            provides=("example/v1",),
            source="https://example.invalid/plugin.whl",
            content_digest="sha256:abc",
        )
    )
    catalog.allowlist("example", "sample", "1", content_digest="sha256:abc")
    with pytest.raises(ValueError, match="source"):
        catalog.freeze()


def test_catalog_rejects_digest_mismatch() -> None:
    catalog = _catalog(
        PluginManifest(
            plugin_id="sample",
            version="1",
            provides=("example/v1",),
            content_digest="sha256:abc",
        )
    )
    catalog.allowlist("example", "sample", "1", content_digest="sha256:def")
    with pytest.raises(ValueError, match="digest mismatch"):
        catalog.freeze()
