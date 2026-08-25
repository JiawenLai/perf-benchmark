from __future__ import annotations

import asyncio
import os
import platform
import shutil
import subprocess
import time
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Mapping, Sequence

from perf_benchmark.core.provenance import canonical_hash
from perf_benchmark.results.findings import EvidenceRef, Finding

_AVAILABLE = "available"
_UNAVAILABLE = "unavailable"
_FAILED = "failed"


class ProfilerKind(StrEnum):
    NSIGHT_SYSTEMS = "nsight-systems"
    NSIGHT_COMPUTE = "nsight-compute"
    CUDA_OPERATOR_TRACE = "cuda-operator-trace"


@dataclass(frozen=True, slots=True)
class WorkloadReplayIdentity:
    run_id: str
    trial_id: str
    workload_identity: str
    selected_ids_hash: str
    component_graph_hash: str

    def __post_init__(self) -> None:
        if not all(
            (
                self.run_id,
                self.trial_id,
                self.workload_identity,
                self.selected_ids_hash,
                self.component_graph_hash,
            )
        ):
            raise ValueError("profiler replay identity fields must not be empty")

    @property
    def identity(self) -> str:
        return canonical_hash(
            {
                "run_id": self.run_id,
                "trial_id": self.trial_id,
                "workload_identity": self.workload_identity,
                "selected_ids_hash": self.selected_ids_hash,
                "component_graph_hash": self.component_graph_hash,
            }
        )


@dataclass(frozen=True, slots=True)
class ProfilerConfig:
    kind: ProfilerKind
    executable: str | None = None
    timeout_s: float = 300.0
    max_artifact_bytes: int = 64 * 1024 * 1024
    max_output_bytes: int = 64 * 1024

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", ProfilerKind(self.kind))
        if self.timeout_s <= 0 or self.max_artifact_bytes <= 0 or self.max_output_bytes <= 0:
            raise ValueError("profiler bounds must be positive")


@dataclass(frozen=True, slots=True)
class ProfilerCapability:
    status: str
    kind: ProfilerKind
    executable: str | None
    tool_version: str | None
    reason: str | None = None
    environment: Mapping[str, object] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.status not in {_AVAILABLE, _UNAVAILABLE}:
            raise ValueError("invalid profiler capability status")
        object.__setattr__(self, "environment", dict(self.environment or {}))


@dataclass(frozen=True, slots=True)
class ProfilerResult:
    status: str
    kind: ProfilerKind
    run_id: str
    trial_id: str
    replay_identity: str
    started_ns: int
    ended_ns: int
    exit_code: int | None
    artifact_path: str | None
    artifact_bytes: int
    artifact_truncated: bool
    stdout: str
    stderr: str
    provenance: Mapping[str, object]
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.status not in {_AVAILABLE, _UNAVAILABLE, _FAILED}:
            raise ValueError("invalid profiler result status")
        if self.ended_ns < self.started_ns or self.artifact_bytes < 0:
            raise ValueError("invalid profiler result bounds")

    def evidence_ref(self) -> EvidenceRef:
        return EvidenceRef(
            "profiler-trace",
            self.replay_identity,
            {
                "run_id": self.run_id,
                "trial_id": self.trial_id,
                "kind": self.kind.value,
                "status": self.status,
            },
        )


class NsightProfilerAdapter:
    """Run one explicitly requested profiler window in a separate process."""

    def __init__(self, config: ProfilerConfig):
        self.config = config

    def validate_capability(self) -> ProfilerCapability:
        executable = (
            self.config.executable
            or {
                ProfilerKind.NSIGHT_SYSTEMS: "nsys",
                ProfilerKind.NSIGHT_COMPUTE: "ncu",
                ProfilerKind.CUDA_OPERATOR_TRACE: "nsys",
            }[self.config.kind]
        )
        path = shutil.which(executable)
        environment = {
            "platform": platform.platform(),
            "cuda_visible_devices": os.getenv("CUDA_VISIBLE_DEVICES"),
        }
        if path is None:
            return ProfilerCapability(
                _UNAVAILABLE,
                self.config.kind,
                executable,
                None,
                f"profiler executable not found: {executable}",
                environment,
            )
        try:
            completed = subprocess.run(
                [path, "--version"], capture_output=True, text=True, timeout=5, check=False
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            return ProfilerCapability(
                _UNAVAILABLE,
                self.config.kind,
                path,
                None,
                f"version probe failed: {type(error).__name__}",
                environment,
            )
        version = (
            (completed.stdout or completed.stderr).strip().splitlines()[0][:256]
            if (completed.stdout or completed.stderr).strip()
            else None
        )
        if completed.returncode != 0 or not version:
            return ProfilerCapability(
                _UNAVAILABLE,
                self.config.kind,
                path,
                version,
                "profiler version is unavailable",
                environment,
            )
        return ProfilerCapability(
            _AVAILABLE, self.config.kind, path, version, environment=environment
        )

    async def run_diagnostic(
        self,
        replay: WorkloadReplayIdentity,
        workload_command: Sequence[str],
        *,
        artifact_path: str | Path | None = None,
        expected_replay_identity: str | None = None,
    ) -> ProfilerResult:
        """Run a profiler window; this method never participates in benchmark timing."""
        if expected_replay_identity is not None and expected_replay_identity != replay.identity:
            raise ValueError("workload replay identity does not match the diagnostic request")
        capability = self.validate_capability()
        started = time.time_ns()
        if capability.status == _UNAVAILABLE:
            return self._result(replay, started, capability, None, "", "")
        if not workload_command or any(
            not isinstance(item, str) or not item for item in workload_command
        ):
            raise ValueError("workload command must contain non-empty strings")
        command = self._command(capability.executable, workload_command, artifact_path)
        try:
            completed = await asyncio.to_thread(
                subprocess.run,
                command,
                capture_output=True,
                timeout=self.config.timeout_s,
                check=False,
                start_new_session=True,
            )
            stdout = _bounded_text(completed.stdout, self.config.max_output_bytes)
            stderr = _bounded_text(completed.stderr, self.config.max_output_bytes)
            result = self._result(replay, started, capability, completed.returncode, stdout, stderr)
        except subprocess.TimeoutExpired as error:
            result = self._result(
                replay,
                started,
                capability,
                None,
                _bounded_text(error.stdout, self.config.max_output_bytes),
                _bounded_text(error.stderr, self.config.max_output_bytes),
                reason="profiler timed out",
            )
        except OSError as error:
            result = self._result(
                replay,
                started,
                capability,
                None,
                "",
                "",
                reason=f"profiler process failed: {type(error).__name__}",
            )
        return _with_artifact(result, artifact_path, self.config.max_artifact_bytes)

    def _command(
        self, executable: str | None, workload: Sequence[str], artifact: str | Path | None
    ) -> list[str]:
        assert executable
        prefix = (
            [executable, "profile"]
            if self.config.kind is ProfilerKind.NSIGHT_SYSTEMS
            else [executable]
        )
        if self.config.kind is ProfilerKind.CUDA_OPERATOR_TRACE:
            prefix += ["--trace=cuda,nvtx"]
        if artifact is not None:
            prefix += ["-o", str(artifact)]
        return (
            [*prefix, "--", *workload]
            if self.config.kind is ProfilerKind.NSIGHT_SYSTEMS
            else [*prefix, *workload]
        )

    def _result(self, replay, started, capability, code, stdout, stderr, reason=None):
        ended = time.time_ns()
        if capability.status == _UNAVAILABLE:
            status = _UNAVAILABLE
        else:
            status = _FAILED if reason or code not in (0, None) else _AVAILABLE
        return ProfilerResult(
            status,
            self.config.kind,
            replay.run_id,
            replay.trial_id,
            replay.identity,
            started,
            ended,
            code,
            None,
            0,
            False,
            stdout,
            stderr,
            {
                "plugin": "nsight-profiler",
                "kind": self.config.kind.value,
                "tool_version": capability.tool_version,
                "environment": dict(capability.environment),
                "window_start_ns": started,
                "window_end_ns": ended,
                "command_summary": self.config.kind.value,
            },
            reason or capability.reason,
        )


def _bounded_text(value: bytes | str | None, limit: int) -> str:
    text = value.decode("utf-8", "replace") if isinstance(value, bytes) else (value or "")
    return text[:limit]


def _with_artifact(result: ProfilerResult, path: str | Path | None, limit: int) -> ProfilerResult:
    if path is None or result.status != _AVAILABLE:
        return result
    target = Path(path)
    try:
        size = target.stat().st_size
    except OSError as error:
        return replace(
            result, status=_FAILED, reason=f"artifact unavailable: {type(error).__name__}"
        )
    return replace(
        result,
        artifact_path=str(target),
        artifact_bytes=min(size, limit),
        artifact_truncated=size > limit,
    )


def profiler_finding(result: ProfilerResult) -> Finding:
    status = _AVAILABLE if result.status == _AVAILABLE else _UNAVAILABLE
    conclusion = "profiler trace is available"
    confidence = 1.0
    if status != _AVAILABLE:
        conclusion = result.reason or "profiler unavailable"
        confidence = 0.0
    return Finding(
        f"profiler:{result.replay_identity}",
        "profiler-trace",
        conclusion,
        confidence,
        status,
        f"{result.started_ns}:{result.ended_ns}",
        (result.run_id,),
        (result.trial_id,),
        (result.evidence_ref(),),
        dict(result.provenance),
    )


__all__ = [
    "ProfilerKind",
    "ProfilerConfig",
    "ProfilerCapability",
    "ProfilerResult",
    "WorkloadReplayIdentity",
    "NsightProfilerAdapter",
    "profiler_finding",
]
