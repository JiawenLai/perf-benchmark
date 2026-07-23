from __future__ import annotations

import os
import shutil
import subprocess
import time
import urllib.request
import uuid
from dataclasses import dataclass, field

import pytest


def _run(*args: str, timeout: float = 120, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        args,
        check=check,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be a boolean, got {value!r}")


@dataclass(frozen=True)
class OllamaCleanupPolicy:
    """Controls disposable container cleanup and reusable Docker cache retention."""

    keep_image: bool = True
    keep_model_cache: bool = True
    keep_container: bool = False
    cache_volume: str | None = None

    @classmethod
    def from_environment(cls) -> "OllamaCleanupPolicy":
        return cls(
            keep_image=_env_bool("PERF_OLLAMA_KEEP_IMAGE", True),
            keep_model_cache=_env_bool("PERF_OLLAMA_KEEP_MODEL_CACHE", True),
            keep_container=_env_bool("PERF_OLLAMA_KEEP_CONTAINER", False),
            cache_volume=os.getenv("PERF_OLLAMA_CACHE_VOLUME") or None,
        )


def _volume_plan(policy: OllamaCleanupPolicy, suffix: str) -> tuple[str, bool]:
    """Return (volume name, fixture_owns_volume).

    An explicitly configured volume is always treated as externally managed. The
    default retained cache has a stable name; disabling model-cache retention uses
    a unique disposable volume so cleanup can never remove a user's volume.
    """
    if policy.cache_volume:
        return policy.cache_volume, False
    if policy.keep_model_cache:
        return os.getenv(
            "PERF_OLLAMA_DEFAULT_CACHE_VOLUME", "perf-benchmark-e2e-ollama-cache"
        ), False
    return f"perf-benchmark-e2e-{suffix}", True


@dataclass
class OllamaService:
    container: str
    volume: str
    base_url: str
    models: set[str] = field(default_factory=set)

    def refresh_models(self) -> None:
        result = _run(
            "docker",
            "exec",
            self.container,
            "ollama",
            "list",
            timeout=60,
            check=False,
        )
        if result.returncode != 0:
            return
        for line in result.stdout.splitlines():
            fields = line.split()
            if fields and fields[0].upper() != "NAME":
                self.models.add(fields[0])

    def pull(self, model: str) -> None:
        if model in self.models:
            return
        timeout = float(os.getenv("PERF_OLLAMA_PULL_TIMEOUT_S", "1800"))
        attempts = max(1, int(os.getenv("PERF_OLLAMA_PULL_ATTEMPTS", "5")))
        result = None
        for attempt in range(1, attempts + 1):
            result = _run(
                "docker",
                "exec",
                self.container,
                "ollama",
                "pull",
                model,
                timeout=timeout,
                check=False,
            )
            if result.returncode == 0 and "success" in result.stdout + result.stderr:
                self.models.add(model)
                return
            if attempt < attempts:
                time.sleep(min(5 * attempt, 30))
        output = (result.stdout + result.stderr)[-8_000:] if result is not None else ""
        raise AssertionError(
            f"Ollama model pull failed after {attempts} attempts: {model}\n{output}"
        )


def _container_proxy_args() -> list[str]:
    result: list[str] = []
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"):
        value = os.getenv(f"PERF_OLLAMA_{name}") or os.getenv(name)
        if value:
            result.extend(("-e", f"{name}={value}"))
    return result


def _wait_ready(base_url: str, timeout: float = 60) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/api/version", timeout=2) as response:
                if response.status == 200:
                    return
        except OSError:
            time.sleep(0.5)
    raise AssertionError("disposable Ollama did not become ready")


def _seed_model_volume(image: str, volume: str) -> None:
    source = os.getenv("PERF_OLLAMA_SEED_VOLUME")
    if not source:
        return
    _run("docker", "volume", "inspect", source)
    _run(
        "docker",
        "run",
        "--rm",
        "--entrypoint",
        "/bin/cp",
        "--volume",
        f"{source}:/source:ro",
        "--volume",
        f"{volume}:/destination",
        image,
        "-a",
        "/source/.",
        "/destination/",
        timeout=600,
    )


def _cleanup_ollama_resources(
    *,
    container: str,
    volume: str,
    image: str,
    policy: OllamaCleanupPolicy,
    fixture_owns_volume: bool,
    image_existed: bool,
) -> None:
    if not policy.keep_container:
        _run("docker", "stop", container, timeout=60, check=False)
        _run("docker", "rm", container, timeout=60, check=False)
        assert _run("docker", "container", "inspect", container, check=False).returncode != 0
    # A retained container still references its volume; leave that volume in
    # place even when the caller requested an ephemeral cache for normal runs.
    if fixture_owns_volume and not policy.keep_container:
        _run("docker", "volume", "rm", volume, timeout=60, check=False)
        assert _run("docker", "volume", "inspect", volume, check=False).returncode != 0
    if not policy.keep_image and not image_existed:
        _run("docker", "image", "rm", image, timeout=120, check=False)


@pytest.fixture(scope="session")
def ollama_service() -> OllamaService:
    if shutil.which("docker") is None:
        pytest.fail("Docker CLI is required for Ollama E2E tests")
    _run("docker", "info", timeout=30)
    suffix = uuid.uuid4().hex[:10]
    container = f"perf-benchmark-e2e-{suffix}"
    policy = OllamaCleanupPolicy.from_environment()
    volume, fixture_owns_volume = _volume_plan(policy, suffix)
    image = os.getenv("PERF_OLLAMA_IMAGE", "ollama/ollama:latest")
    image_existed = _run("docker", "image", "inspect", image, check=False).returncode == 0
    volume_existed = _run("docker", "volume", "inspect", volume, check=False).returncode == 0
    _run("docker", "volume", "create", volume)
    try:
        if not volume_existed:
            _seed_model_volume(image, volume)
        command = [
            "docker",
            "run",
            "--detach",
            "--name",
            container,
            "--label",
            "perf-benchmark.e2e=true",
            "--publish",
            "127.0.0.1::11434",
            "-e",
            "OLLAMA_NUM_GPU=0",
            "-e",
            "OLLAMA_KEEP_ALIVE=0",
            "-e",
            "OLLAMA_MAX_LOADED_MODELS=1",
            "-e",
            f"OLLAMA_MAX_TRANSFER_STREAMS={os.getenv('PERF_OLLAMA_TRANSFER_STREAMS', '1')}",
            *_container_proxy_args(),
            "--volume",
            f"{volume}:/root/.ollama",
            image,
        ]
        _run(*command, timeout=600)
        address = _run("docker", "port", container, "11434/tcp").stdout.strip()
        service = OllamaService(container, volume, f"http://{address}")
        _wait_ready(service.base_url)
        service.refresh_models()
        yield service
    finally:
        _cleanup_ollama_resources(
            container=container,
            volume=volume,
            image=image,
            policy=policy,
            fixture_owns_volume=fixture_owns_volume,
            image_existed=image_existed,
        )
