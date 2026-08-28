"""One-shot Observation Exposition bind guidance for TUI Host (ADR-0088 / ADR-0090)."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from rich.panel import Panel
from rich.text import Text

from perf_benchmark.application.observability.observation_exposition import ObservationExposition
from perf_benchmark.config.models import EffectiveConfig
from perf_benchmark.results.quality_config import ObservationExpositionConfig
from perf_benchmark.tui.definition import overlay_observation_exposition

BindHook = Callable[[str, int], None]
GuideFn = Callable[[str, int, str], Awaitable[str | None]]
CommitFn = Callable[[EffectiveConfig], None]


def probe_exposition_bind(host: str, port: int) -> None:
    """Bind then release so Headless Run Service can listen on the same address."""

    exposition = ObservationExposition(ObservationExpositionConfig(host=host, port=port))
    exposition.start()
    exposition.stop()


def set_observation_exposition(
    config: EffectiveConfig, *, host: str, port: int
) -> EffectiveConfig:
    """Write host/port onto an in-memory EffectiveConfig. Does not rewrite the Case file."""

    quality = config.quality.model_copy(
        update={
            "observation_exposition": ObservationExpositionConfig(host=host, port=port)
        }
    )
    overlaid = config.model_copy(update={"quality": quality})
    overlaid.attach_plugin_provenance(config.plugin_set, config.contract_bindings)
    return overlaid


def parse_host_port(raw: str, *, default_host: str) -> tuple[str, int]:
    text = raw.strip()
    if not text:
        raise ValueError("Observation Exposition host:port is required")
    if ":" in text:
        host, _, port_text = text.rpartition(":")
        host = host.strip() or default_host
    else:
        host = default_host
        port_text = text
    try:
        port = int(port_text)
    except ValueError as error:
        raise ValueError(f"invalid Observation Exposition port: {port_text!r}") from error
    if port < 0 or port > 65535:
        raise ValueError(f"invalid Observation Exposition port: {port}")
    if not host:
        raise ValueError("Observation Exposition host is required")
    return host, port


def render_bind_guide(*, host: str, port: int, error: str) -> Panel:
    return Panel(
        Text.assemble(
            (error, "bold red"),
            "\n",
            (f"Enter host:port for one retry (was {host}:{port})", ""),
        ),
        title="ask · Observation Exposition",
        subtitle="second failure blocks /run",
        border_style="yellow",
        padding=(0, 1),
    )


def suggested_bind(host: str, port: int) -> str:
    if 0 < port < 65535:
        return f"{host}:{port + 1}"
    return f"{host}:9108"


async def ensure_bound_exposition(
    config: EffectiveConfig,
    *,
    binder: BindHook | None = None,
    guide: GuideFn,
    commit: CommitFn,
    persist_choice: CommitFn | None = None,
) -> EffectiveConfig:
    """Overlay omitted exposition, probe bind, guide once, retry once.

    A second bind failure raises RuntimeError so the TUI blocks /run. There is no
    fallback to diagnostics_json or an in-process registry.
    """

    probe = binder if binder is not None else probe_exposition_bind
    config = overlay_observation_exposition(config)
    expo = config.quality.observation_exposition
    if expo is None:
        raise RuntimeError("Observation Exposition overlay is missing")
    host, port = expo.host, int(expo.port)
    try:
        probe(host, port)
    except (OSError, RuntimeError) as first:
        answer = await guide(host, port, str(first))
        if answer is None:
            raise asyncio.CancelledError
        chosen_host, chosen_port = parse_host_port(answer, default_host=host)
        config = set_observation_exposition(config, host=chosen_host, port=chosen_port)
        commit(config)
        if persist_choice is not None:
            persist_choice(config)
        try:
            probe(chosen_host, chosen_port)
        except (OSError, RuntimeError) as second:
            raise RuntimeError(str(second)) from second
        return config
    commit(config)
    return config
