from pathlib import Path

import pytest
from pydantic import ValidationError

from perf_benchmark.plugins.host.registry import PluginRegistry
from perf_benchmark.plugins import register
from perf_benchmark.plugins.host.contracts import DefinitionCompileContext
from perf_benchmark.plugins.host.contracts import ProtocolProvider


def _catalog() -> PluginRegistry:
    catalog = PluginRegistry()
    register(catalog)
    catalog.freeze()
    return catalog


def _protocol(catalog, plugin, config, tmp_path):
    return catalog.create(
        "protocol",
        plugin,
        config,
        context=DefinitionCompileContext(tmp_path / "facts.sqlite"),
        instance_name="protocol",
    )


PROTOCOL_CASES = [
    ("openai-chat", "openai-chat", True),
    ("openai-responses", "openai-responses", True),
    ("kts", "kts", True),
    ("mistral-chat", "mistral-chat", True),
    ("openai-multimodal", "openai-multimodal", True),
    ("mindie", "mindie", True),
    ("openai-completions", "openai-completions", True),
    ("openai-embeddings", "openai-embeddings", False),
    ("openai-rerank", "openai-rerank", False),
    ("openai-audio", "openai-audio", True),
]


@pytest.mark.parametrize(
    ("plugin", "kind", "stream"),
    PROTOCOL_CASES,
)
def test_every_installed_protocol_has_executable_typed_factory(
    tmp_path: Path, plugin: str, kind: str, stream: bool
) -> None:
    catalog = _catalog()
    instance = _protocol(catalog, plugin, {"base_url": "http://target"}, tmp_path)
    provider = instance.provider

    assert isinstance(provider, ProtocolProvider)
    assert provider.target.protocol.kind == kind
    assert provider.target.protocol.stream is stream
    spec_manifest = catalog.resolve("protocol", plugin).manifest()
    assert spec_manifest["source"] == (
        f"perf_benchmark.plugins.protocol.{plugin.removeprefix('').replace('-', '_')}.plugin"
    )
    assert spec_manifest["factory"].startswith(spec_manifest["source"] + ".")


def test_protocol_conformance_cases_cover_every_installed_identity() -> None:
    installed = {
        item.name
        for item in _catalog().all("protocol")
        if item.source.startswith("perf_benchmark.plugins.protocol.")
    }
    assert installed == {plugin for plugin, _kind, _stream in PROTOCOL_CASES}


def test_protocol_activation_rejects_unknown_fields_and_preserves_runtime_headers(
    tmp_path: Path,
) -> None:
    catalog = _catalog()
    with pytest.raises(ValidationError):
        _protocol(
            catalog,
            "openai-responses",
            {"base_url": "http://target", "unknown": True},
            tmp_path,
        )

    provider = _protocol(
        catalog,
        "openai-responses",
        {
            "base_url": "http://target",
            "extra_headers": {"Authorization": "Bearer secret"},
        },
        tmp_path,
    ).provider
    assert provider.target.extra_headers == {"Authorization": "Bearer secret"}


def test_protocol_plugins_preserve_api_key_selection_policy(tmp_path: Path) -> None:
    catalog = _catalog()
    provider = _protocol(
        catalog,
        "openai-responses",
        {
            "base_url": "http://target",
            "api_key_strategy": "random",
            "api_key_weights": [1, 3],
        },
        tmp_path,
    ).provider
    assert provider.target.protocol.api_key_strategy == "random"
    assert provider.target.protocol.api_key_weights == (1, 3)
