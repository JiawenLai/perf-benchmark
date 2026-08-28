"""Abstract Protocol Plugin: wire identity, runtime, and compile envelope."""

from __future__ import annotations

from abc import ABC, abstractmethod

from pydantic import BaseModel

from perf_benchmark.plugins.host.catalog import IndependentPluginCatalog, PluginDescriptor
from perf_benchmark.plugins.host.contracts import DefinitionCompileContext, ProtocolProvider
from perf_benchmark.plugins.protocol.common import (
    ProtocolPluginFactory,
    ProtocolRuntimeDefinition,
)


class ProtocolPlugin(ABC):
    """Abstract Protocol Plugin: one wire protocol, one package.

    Concrete Plugins declare identity, Activation schema, protocol config type,
    and the runtime (client/target/streaming/capabilities). The Chassis compiles
    that into ``ProtocolProvider``.
    """

    version = "1"
    fixed_stream: bool | None = None

    @property
    @abstractmethod
    def plugin(self) -> str:
        """Canonical Protocol Plugin identity (for example ``openai-chat``)."""

    @property
    @abstractmethod
    def config_schema(self) -> type[BaseModel]:
        """Strict Activation schema (base URL, endpoint, stream, keys, extras)."""

    @property
    @abstractmethod
    def protocol_type(self) -> type:
        """Chassis protocol config model compiled into ``TargetConfig.protocol``."""

    @property
    @abstractmethod
    def runtime(self) -> ProtocolRuntimeDefinition:
        """Client/target types, streaming, reserved body fields, and capabilities."""

    def create(
        self, config: BaseModel, context: DefinitionCompileContext
    ) -> ProtocolProvider:
        return ProtocolPluginFactory(
            self.protocol_type,
            self.runtime,
            fixed_stream=self.fixed_stream,
        )(config, context)

    def __call__(
        self, config: BaseModel, context: DefinitionCompileContext
    ) -> ProtocolProvider:
        return self.create(config, context)

    def descriptor(self) -> PluginDescriptor:
        return PluginDescriptor(
            plugin=self.plugin,
            version=self.version,
            scope="run",
            config_schema=self.config_schema,
            provides=("protocol",),
            factory=self,
            source=type(self).__module__,
        )

    def register(self, catalog: IndependentPluginCatalog) -> None:
        catalog.register(self.descriptor())


__all__ = ["ProtocolPlugin", "ProtocolRuntimeDefinition"]
