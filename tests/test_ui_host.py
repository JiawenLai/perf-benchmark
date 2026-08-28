from __future__ import annotations

import pytest

from perf_benchmark.application.hosts.ui_host import (
    UIHostApi,
    UIPluginManifest,
    UIPluginRegistry,
    UIPluginSpec,
)


def _spec(factory):
    return UIPluginSpec(
        UIPluginManifest("ui.example", "1", runtime="browser-bundle", provides=("ui",)), factory
    )


def test_ui_roster_is_allowlisted_and_mounts_only_typed_contributions():
    registry = UIPluginRegistry()
    registry.register(_spec(lambda host: host.panel("latency", metric="p99")))
    registry.allowlist("ui.example")
    registry.freeze()

    host = UIHostApi()
    contributions = registry.mount(host)
    assert registry.roster()[0]["plugin_id"] == "ui.example"
    assert contributions[0].kind == "panel"


def test_ui_host_rejects_remote_assets_and_unallowlisted_plugins():
    registry = UIPluginRegistry()
    registry.register(
        _spec(lambda host: host.route("/remote", src="https://example.invalid/app.js"))
    )
    with pytest.raises(ValueError, match="not allowlisted"):
        registry.freeze()

    registry.allowlist("ui.example")
    registry.freeze()
    with pytest.raises(ValueError, match="packaged/local"):
        registry.mount(UIHostApi())


def test_ui_plugin_cannot_mount_before_registry_freeze():
    registry = UIPluginRegistry()
    registry.register(_spec(lambda host: host.command("run")))
    with pytest.raises(RuntimeError, match="frozen"):
        registry.mount(UIHostApi())
