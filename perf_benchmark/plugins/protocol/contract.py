"""Abstract Protocol Plugin: wire identity, runtime, and compile envelope."""

from __future__ import annotations

from abc import ABC, abstractmethod

from pydantic import BaseModel

from perf_benchmark.plugins.host.registry import PluginRegistry, PluginSpec
from perf_benchmark.plugins.host.contracts import DefinitionCompileContext, ProtocolProvider
from perf_benchmark.plugins.protocol.common import (
    ProtocolPluginFactory,
    ProtocolRuntimeDefinition,
)


class ProtocolPlugin(ABC):
    """Abstract Protocol Plugin: one wire protocol, one package.

    Concrete Plugins declare identity, configuration model, protocol config type,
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
    def config_model(self) -> type[BaseModel]:
        """Strict configuration model (base URL, endpoint, stream, keys, extras)."""

    @property
    @abstractmethod
    def protocol_type(self) -> type:
        """Chassis protocol config model compiled into ``TargetConfig.protocol``."""

    @property
    @abstractmethod
    def runtime(self) -> ProtocolRuntimeDefinition:
        """Client/target types, streaming, reserved body fields, and capabilities."""

    def create(self, config: BaseModel, context: DefinitionCompileContext) -> ProtocolProvider:
        return ProtocolPluginFactory(
            self.protocol_type,
            self.runtime,
            fixed_stream=self.fixed_stream,
        )(config, context)

    def __call__(self, config: BaseModel, context: DefinitionCompileContext) -> ProtocolProvider:
        return self.create(config, context)

    def spec(self) -> PluginSpec:
        return PluginSpec(
            name=self.plugin,
            kind="protocol",
            version=self.version,
            config_model=self.config_model,
            factory=self,
            capabilities=self.runtime.capabilities,
            source=type(self).__module__,
        )

    def register(self, registry: PluginRegistry) -> None:
        registry.register(self.spec())


__all__ = ["ProtocolPlugin", "ProtocolRuntimeDefinition"]
