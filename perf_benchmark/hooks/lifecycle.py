"""Write a LifecycleNote from the frozen run.completed snapshot.

LifecycleNote = {
    mount: "hooks.lifecycle",
    event: "run.completed",
    run_id: str,
    stage: str | None,
    at: str,
    at_ns: int,
    status: str,
}

The host emits run.completed with no payload. The dispatcher freezes
event.to_dict() and hands that mapping to this background hook. The note
copies the snapshot identity and data.status. Other data keys are dropped.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TypedDict

import orjson

from perf_benchmark.core.lifecycle import RUN_COMPLETED, LifecycleEvent
from perf_benchmark.pipeline.hooks import HookContext, HookRegistry, HookSpec

MOUNT = "hooks.lifecycle"
EVENT = RUN_COMPLETED
_RESULT_SUFFIXES = (".sqlite", ".sqlite-wal", ".sqlite-shm", ".parquet")


class LifecycleNote(TypedDict):
    mount: str
    event: str
    run_id: str
    stage: str | None
    at: str
    at_ns: int
    status: str


def parse_settings(settings: dict) -> dict:
    unknown = sorted(set(settings) - {"output"})
    if unknown:
        raise ValueError("unknown lifecycle hook settings: " + ", ".join(unknown))
    output = settings.get("output", "lifecycle.json")
    if not isinstance(output, str) or not output.strip():
        raise ValueError("lifecycle.output must be a nonempty path")
    if Path(output).expanduser().name.lower().endswith(_RESULT_SUFFIXES):
        raise ValueError("lifecycle.output must not replace a result database")
    return {"output": output}


class LifecycleHook:
    def __init__(self, settings: dict) -> None:
        self.output = parse_settings(settings)["output"]

    async def handle(
        self, event: LifecycleEvent, payload: object, ctx: HookContext
    ) -> None:
        note = project_note(event, payload)
        path = (ctx.base_dir / Path(self.output).expanduser()).resolve()
        await asyncio.to_thread(write_note, note, path)


def project_note(event: LifecycleEvent, payload: object) -> LifecycleNote:
    if event.name != EVENT:
        raise ValueError("lifecycle must observe run.completed")
    if not isinstance(payload, Mapping):
        raise TypeError("lifecycle payload must be a frozen event snapshot")
    if payload.get("name") != EVENT:
        raise ValueError("lifecycle snapshot event must be run.completed")
    data = payload.get("data", {})
    if not isinstance(data, Mapping):
        raise TypeError("lifecycle snapshot data must be a mapping")
    status = data.get("status")
    if not isinstance(status, str) or not status:
        raise ValueError("lifecycle snapshot requires data.status")
    run_id = payload.get("run_id")
    at = payload.get("at")
    at_ns = payload.get("at_ns")
    stage = payload.get("stage")
    if not isinstance(run_id, str) or not run_id:
        raise ValueError("lifecycle snapshot requires run_id")
    if not isinstance(at, str) or not at:
        raise ValueError("lifecycle snapshot requires at")
    if isinstance(at_ns, bool) or not isinstance(at_ns, int):
        raise ValueError("lifecycle snapshot requires at_ns")
    if stage is not None and not isinstance(stage, str):
        raise TypeError("lifecycle snapshot stage must be a string or null")
    return {
        "mount": MOUNT,
        "event": EVENT,
        "run_id": run_id,
        "stage": stage,
        "at": at,
        "at_ns": at_ns,
        "status": status,
    }


def write_note(note: LifecycleNote, path: Path) -> None:
    payload = orjson.dumps(note, option=orjson.OPT_INDENT_2)
    if not payload.endswith(b"\n"):
        payload += b"\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(
            dir=path.parent, prefix=".lifecycle-", suffix=".json", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
        temporary.replace(path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def register(registry: HookRegistry) -> None:
    registry.register(HookSpec(
        "lifecycle",
        LifecycleHook,
        "Write a LifecycleNote from the frozen run.completed snapshot",
        settings_schema=parse_settings,
    ))
