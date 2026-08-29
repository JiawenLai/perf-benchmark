from __future__ import annotations

import asyncio
import subprocess

from perf_benchmark.application.observability.profiler import (
    NsightProfilerAdapter,
    ProfilerConfig,
    ProfilerKind,
    WorkloadReplayIdentity,
    profiler_finding,
)


def _replay() -> WorkloadReplayIdentity:
    return WorkloadReplayIdentity("run-1", "trial-1", "workload-1", "ids-1", "graph-1")


def test_missing_tool_is_explicitly_unavailable(monkeypatch):
    monkeypatch.setattr("perf_benchmark.application.observability.profiler.shutil.which", lambda _: None)
    result = asyncio.run(NsightProfilerAdapter(ProfilerConfig(ProfilerKind.NSIGHT_SYSTEMS)).run_diagnostic(_replay(), ("load",)))
    assert result.status == "unavailable"
    assert "not found" in result.reason
    assert profiler_finding(result).status == "unavailable"


def test_diagnostic_uses_isolated_subprocess_and_bounded_artifacts(monkeypatch, tmp_path):
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        if command[-1] == "--version":
            return subprocess.CompletedProcess(command, 0, "Nsight 2026.1\n", "")
        (tmp_path / "trace.qdrep").write_bytes(b"x" * 20)
        return subprocess.CompletedProcess(command, 0, b"ok", b"")

    monkeypatch.setattr("perf_benchmark.application.observability.profiler.shutil.which", lambda _: "/usr/bin/nsys")
    monkeypatch.setattr("perf_benchmark.application.observability.profiler.subprocess.run", fake_run)
    adapter = NsightProfilerAdapter(ProfilerConfig(ProfilerKind.NSIGHT_SYSTEMS, max_artifact_bytes=8))
    result = asyncio.run(adapter.run_diagnostic(_replay(), ("replay", "--frozen"), artifact_path=tmp_path / "trace.qdrep"))
    assert result.status == "available"
    assert result.artifact_bytes == 8
    assert result.artifact_truncated is True
    assert calls[1][1]["start_new_session"] is True
    assert result.provenance["tool_version"] == "Nsight 2026.1"


def test_replay_identity_mismatch_fails_before_tool_probe(monkeypatch):
    adapter = NsightProfilerAdapter(ProfilerConfig(ProfilerKind.NSIGHT_COMPUTE))
    monkeypatch.setattr(adapter, "validate_capability", lambda: (_ for _ in ()).throw(AssertionError("probed")))
    try:
        asyncio.run(adapter.run_diagnostic(_replay(), ("load",), expected_replay_identity="wrong"))
    except ValueError as error:
        assert "replay identity" in str(error)
    else:
        raise AssertionError("expected identity validation failure")
