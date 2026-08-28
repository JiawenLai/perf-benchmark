from __future__ import annotations

import subprocess

import pytest

import conftest as e2e_conftest


def test_default_policy_retains_image_and_model_cache_but_removes_container(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PERF_OLLAMA_DEFAULT_CACHE_VOLUME", raising=False)
    policy = e2e_conftest.OllamaCleanupPolicy()

    assert policy.keep_image is True
    assert policy.keep_model_cache is True
    assert policy.keep_container is False
    assert e2e_conftest._volume_plan(policy, "abc123") == (
        "perf-benchmark-e2e-ollama-cache",
        False,
    )


def test_environment_policy_and_volume_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PERF_OLLAMA_KEEP_IMAGE", "false")
    monkeypatch.setenv("PERF_OLLAMA_KEEP_MODEL_CACHE", "off")
    monkeypatch.setenv("PERF_OLLAMA_KEEP_CONTAINER", "yes")
    monkeypatch.setenv("PERF_OLLAMA_CACHE_VOLUME", "team-ollama-cache")

    policy = e2e_conftest.OllamaCleanupPolicy.from_environment()

    assert policy == e2e_conftest.OllamaCleanupPolicy(
        keep_image=False,
        keep_model_cache=False,
        keep_container=True,
        cache_volume="team-ollama-cache",
    )
    assert e2e_conftest._volume_plan(policy, "abc123") == ("team-ollama-cache", False)


def test_invalid_environment_boolean_fails_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PERF_OLLAMA_KEEP_IMAGE", "maybe")

    with pytest.raises(ValueError, match="PERF_OLLAMA_KEEP_IMAGE"):
        e2e_conftest.OllamaCleanupPolicy.from_environment()


def test_model_list_is_reused_before_pull(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(*args: str, **kwargs):
        assert args[:5] == ("docker", "exec", "container", "ollama", "list")
        return subprocess.CompletedProcess(
            args,
            0,
            stdout="NAME ID SIZE MODIFIED\nqwen3.5:0.8b abc 1GB now\n",
            stderr="",
        )

    monkeypatch.setattr(e2e_conftest, "_run", fake_run)
    service = e2e_conftest.OllamaService("container", "volume", "http://127.0.0.1")

    service.refresh_models()

    assert service.models == {"qwen3.5:0.8b"}


def test_pull_skips_a_model_found_in_the_persistent_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_if_called(*args: str, **kwargs):
        raise AssertionError(f"unexpected Docker call: {args}")

    monkeypatch.setattr(e2e_conftest, "_run", fail_if_called)
    service = e2e_conftest.OllamaService("container", "volume", "http://127.0.0.1")
    service.models.add("qwen3.5:0.8b")

    service.pull("qwen3.5:0.8b")


def test_cleanup_removes_only_disposable_resources(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []

    def fake_run(*args: str, **kwargs):
        calls.append(args)
        if args[:3] == ("docker", "container", "inspect"):
            return subprocess.CompletedProcess(args, 1, stdout="", stderr="")
        if args[:3] == ("docker", "volume", "inspect"):
            return subprocess.CompletedProcess(args, 1, stdout="", stderr="")
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(e2e_conftest, "_run", fake_run)
    e2e_conftest._cleanup_ollama_resources(
        container="container",
        volume="volume",
        image="ollama/ollama:latest",
        policy=e2e_conftest.OllamaCleanupPolicy(
            keep_image=False,
            keep_model_cache=False,
            keep_container=False,
        ),
        fixture_owns_volume=True,
        image_existed=False,
    )

    assert ("docker", "rm", "-f", "container") in calls
    assert ("docker", "stop", "container") not in calls
    assert ("docker", "volume", "rm", "volume") in calls
    assert ("docker", "image", "rm", "ollama/ollama:latest") in calls


def test_retained_container_also_retains_its_volume(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []

    def fake_run(*args: str, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(e2e_conftest, "_run", fake_run)
    e2e_conftest._cleanup_ollama_resources(
        container="container",
        volume="volume",
        image="ollama/ollama:latest",
        policy=e2e_conftest.OllamaCleanupPolicy(
            keep_image=True,
            keep_model_cache=False,
            keep_container=True,
        ),
        fixture_owns_volume=True,
        image_existed=False,
    )

    assert calls == []


def test_disposable_container_run_uses_rm_and_owner_labels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(e2e_conftest.os, "getpid", lambda: 42)
    command = e2e_conftest._container_run_command(
        container="c1",
        volume="v1",
        image="ollama/ollama:latest",
        policy=e2e_conftest.OllamaCleanupPolicy(),
    )

    assert command[:4] == ["docker", "run", "--detach", "--rm"]
    assert "perf-benchmark.e2e.owner-pid=42" in command
    assert "perf-benchmark.e2e.keep-container=false" in command


def test_retained_container_run_omits_rm(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(e2e_conftest.os, "getpid", lambda: 42)
    command = e2e_conftest._container_run_command(
        container="c1",
        volume="v1",
        image="ollama/ollama:latest",
        policy=e2e_conftest.OllamaCleanupPolicy(keep_container=True),
    )

    assert "--rm" not in command
    assert "perf-benchmark.e2e.keep-container=true" in command


def test_prune_removes_orphans_but_spares_live_and_retained_containers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, ...]] = []

    def fake_run(*args: str, **kwargs):
        calls.append(args)
        if args[:3] == ("docker", "ps", "-a"):
            return subprocess.CompletedProcess(
                args,
                0,
                stdout=(
                    "dead\t1\tfalse\n"
                    "live\t99\tfalse\n"
                    "kept\t1\ttrue\n"
                    "legacy\t\t\n"
                ),
                stderr="",
            )
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(e2e_conftest, "_run", fake_run)
    monkeypatch.setattr(e2e_conftest, "_pid_is_running", lambda pid: pid == 99)
    e2e_conftest._prune_orphan_e2e_containers()

    assert ("docker", "rm", "-f", "dead") in calls
    assert ("docker", "rm", "-f", "legacy") in calls
    assert ("docker", "rm", "-f", "live") not in calls
    assert ("docker", "rm", "-f", "kept") not in calls
