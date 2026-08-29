from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from urllib.parse import urlparse


_KINDS = frozenset({"route", "panel", "chart", "table_column", "command"})
_REMOTE_SCHEMES = frozenset(("http", "https", "javascript", "data"))
_UI_RUNTIMES = frozenset(("in-process", "browser-bundle"))


@dataclass(frozen=True, slots=True)
class UIContribution:
    kind: str
    key: str
    payload: Mapping[str, object]

    def __post_init__(self) -> None:
        if self.kind not in _KINDS or not self.key:
            raise ValueError("UI contribution kind and key are invalid")
        object.__setattr__(self, "payload", MappingProxyType(dict(self.payload)))
        for field in ("url", "script", "src"):
            value = self.payload.get(field)
            if isinstance(value, str) and urlparse(value).scheme in _REMOTE_SCHEMES:
                raise ValueError("UI plugins must use packaged/local assets")


class UIHostApi:
    """Typed contribution API; deliberately exposes no database or plugin objects."""

    def __init__(self) -> None:
        self._contributions: list[UIContribution] = []

    def contribute(self, kind: str, key: str, payload: Mapping[str, object]) -> None:
        self._contributions.append(UIContribution(kind, key, payload))

    def route(self, key: str, **payload: object) -> None:
        self.contribute("route", key, payload)

    def panel(self, key: str, **payload: object) -> None:
        self.contribute("panel", key, payload)

    def chart(self, key: str, **payload: object) -> None:
        self.contribute("chart", key, payload)

    def table_column(self, key: str, **payload: object) -> None:
        self.contribute("table_column", key, payload)

    def command(self, key: str, **payload: object) -> None:
        self.contribute("command", key, payload)

    @property
    def contributions(self) -> tuple[UIContribution, ...]:
        return tuple(self._contributions)


@dataclass(frozen=True, slots=True)
class UIPluginManifest:
    """Validated UI plugin metadata; plugin_instance remains a Host decision."""

    plugin_id: str
    version: str
    runtime: str = "in-process"
    provides: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.plugin_id or not self.version or not self.runtime:
            raise ValueError("plugin manifest identity and runtime must not be empty")
        normalized = tuple(self.provides)
        if any(not isinstance(value, str) or not value for value in normalized):
            raise ValueError("plugin manifest provides must contain non-empty strings")
        object.__setattr__(self, "provides", normalized)


@dataclass(frozen=True, slots=True)
class UIPluginSpec:
    manifest: UIPluginManifest
    factory: Callable[[UIHostApi], None]

    def __post_init__(self) -> None:
        if self.manifest.runtime not in _UI_RUNTIMES:
            raise ValueError("UI plugin runtime is unsupported")
        if not callable(self.factory):
            raise TypeError("UI plugin factory must be callable")


class UIPluginRegistry:
    def __init__(self) -> None:
        self._specs: dict[str, UIPluginSpec] = {}
        self._allowlisted: set[str] = set()
        self._frozen = False

    def register(self, spec: UIPluginSpec) -> None:
        if self._frozen:
            raise RuntimeError("UI plugin registry is frozen")
        if spec.manifest.plugin_id in self._specs:
            raise ValueError("duplicate UI plugin")
        self._specs[spec.manifest.plugin_id] = spec

    def allowlist(self, plugin_id: str) -> None:
        if self._frozen:
            raise RuntimeError("UI plugin registry is frozen")
        if plugin_id not in self._specs:
            raise ValueError("UI plugin is not installed")
        self._allowlisted.add(plugin_id)

    def freeze(self) -> None:
        missing = set(self._specs).difference(self._allowlisted)
        if missing:
            raise ValueError(f"UI plugins are not allowlisted: {sorted(missing)}")
        self._frozen = True

    def roster(self) -> tuple[dict[str, object], ...]:
        return tuple(
            {
                "plugin_id": spec.manifest.plugin_id,
                "version": spec.manifest.version,
                "runtime": spec.manifest.runtime,
                "provides": spec.manifest.provides,
            }
            for spec in sorted(self._specs.values(), key=lambda item: item.manifest.plugin_id)
        )

    def mount(self, host: UIHostApi) -> tuple[UIContribution, ...]:
        if not self._frozen:
            raise RuntimeError("UI plugin registry must be frozen before mount")
        for plugin_id in sorted(self._specs):
            self._specs[plugin_id].factory(host)
        return host.contributions


__all__ = ["UIContribution", "UIHostApi", "UIPluginManifest", "UIPluginRegistry", "UIPluginSpec"]
