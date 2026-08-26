from pathlib import Path

import pytest
from pydantic import ValidationError

from perf_benchmark.plugins.catalog import IndependentPluginCatalog
from perf_benchmark.plugins import register
from perf_benchmark.plugins.contracts import DefinitionCompileContext
from perf_benchmark.plugins.contracts import ProtocolProvider


def _catalog() -> IndependentPluginCatalog:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    return catalog


PROTOCOL_CASES = [
    ("builtin/openai-chat", "openai-chat", True),
    ("builtin/openai-responses", "openai-responses", True),
    ("builtin/kts", "kts", True),
    ("builtin/mistral-chat", "mistral-chat", True),
    ("builtin/openai-multimodal", "openai-multimodal", True),
    ("builtin/mindie", "mindie", True),
    ("builtin/openai-completions", "openai-completions", True),
    ("builtin/openai-embeddings", "openai-embeddings", False),
    ("builtin/openai-rerank", "openai-rerank", False),
    ("builtin/openai-audio", "openai-audio", True),
]


@pytest.mark.parametrize(
    ("plugin", "kind", "stream"),
    PROTOCOL_CASES,
)
def test_every_installed_protocol_has_executable_typed_factory(
    tmp_path: Path, plugin: str, kind: str, stream: bool
) -> None:
    catalog = _catalog()
    activation = catalog.activate(
        {"name": "protocol", "plugin": plugin, "config": {"base_url": "http://target"}},
        expected_scope="run",
    )
    provider = catalog.create_provider(
        activation, "protocol", DefinitionCompileContext(tmp_path / "facts.sqlite")
    )

    assert isinstance(provider, ProtocolProvider)
    assert provider.target.protocol.kind == kind
    assert provider.target.protocol.stream is stream
    assert activation.manifest["source"] == (
        f"perf_benchmark.plugins.protocol.{plugin.removeprefix('builtin/').replace('-', '_')}"
    )
    assert activation.manifest["factory"].startswith(activation.manifest["source"] + ".")


def test_protocol_conformance_cases_cover_every_installed_identity() -> None:
    installed = {
        item["plugin"]
        for item in _catalog().installed()
        if item["source"].startswith("perf_benchmark.plugins.protocol.")
    }
    assert installed == {plugin for plugin, _kind, _stream in PROTOCOL_CASES}


def test_protocol_activation_rejects_unknown_fields_and_preserves_runtime_headers(
    tmp_path: Path,
) -> None:
    catalog = _catalog()
    with pytest.raises(ValidationError):
        catalog.activate(
            {
                "name": "protocol",
                "plugin": "builtin/openai-responses",
                "config": {"base_url": "http://target", "unknown": True},
            },
            expected_scope="run",
        )

    activation = catalog.activate(
        {
            "name": "protocol",
            "plugin": "builtin/openai-responses",
            "config": {
                "base_url": "http://target",
                "extra_headers": {"Authorization": "Bearer secret"},
            },
        },
        expected_scope="run",
    )
    provider = catalog.create_provider(
        activation, "protocol", DefinitionCompileContext(tmp_path / "facts.sqlite")
    )
    assert provider.target.extra_headers == {"Authorization": "Bearer secret"}


def test_protocol_plugins_preserve_api_key_selection_policy(tmp_path: Path) -> None:
    catalog = _catalog()
    activation = catalog.activate(
        {
            "name": "protocol",
            "plugin": "builtin/openai-responses",
            "config": {
                "base_url": "http://target",
                "api_key_strategy": "random",
                "api_key_weights": [1, 3],
            },
        },
        expected_scope="run",
    )
    provider = catalog.create_provider(
        activation, "protocol", DefinitionCompileContext(tmp_path / "facts.sqlite")
    )
    assert provider.target.protocol.api_key_strategy == "random"
    assert provider.target.protocol.api_key_weights == (1, 3)
