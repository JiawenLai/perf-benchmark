"""Canonical Plugin Host package."""

from .activation import ContractBinding, PluginActivation
from .catalog import IndependentPluginCatalog, PluginDescriptor, frozen_catalog
from .contracts import HostContract

__all__ = [
    "ContractBinding",
    "HostContract",
    "IndependentPluginCatalog",
    "PluginActivation",
    "PluginDescriptor",
    "frozen_catalog",
]
