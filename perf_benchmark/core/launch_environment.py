"""Credential overrides scoped to one invocation of the benchmark."""

from contextlib import contextmanager
from contextvars import ContextVar
import os


_overrides = ContextVar("launch_credentials", default=None)


def credential_override(name):
    overrides = _overrides.get()
    return overrides.get(name) if overrides is not None else None


def credential(name):
    value = credential_override(name)
    return os.environ.get(name) if value is None else value


@contextmanager
def launch_environment(values):
    token = _overrides.set(values)
    try:
        yield
    finally:
        _overrides.reset(token)
