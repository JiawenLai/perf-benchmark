"""Host-arch image checks for the benchmark container extension."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BENCH = ROOT / "deploy" / "benchmark"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, BENCH / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _elf(machine):
    blob = bytearray(64)
    blob[0:4] = b"\x7fELF"
    blob[4] = 2
    blob[5] = 1
    blob[18:20] = machine.to_bytes(2, "little")
    return bytes(blob)


def test_native_extension_elf_must_match_the_container_machine():
    checker = _load("check_native_extension")
    checker.check_extension(_elf(62), "x86_64", "amd64")
    checker.check_extension(_elf(183), "aarch64", "arm64")
    checker.check_extension(_elf(62), "x86_64", "")
    with pytest.raises(ValueError, match="does not match container aarch64"):
        checker.check_extension(_elf(62), "aarch64", "arm64")
    with pytest.raises(ValueError, match="TARGETARCH amd64"):
        checker.check_extension(_elf(183), "aarch64", "amd64")
    with pytest.raises(ValueError, match="unsupported TARGETARCH"):
        checker.check_extension(_elf(62), "x86_64", "ppc64le")
    with pytest.raises(ValueError, match="not a little-endian"):
        checker.check_extension(b"not-elf", "x86_64", "amd64")


def test_native_extension_lookup_accepts_the_venv_layout(tmp_path):
    checker = _load("check_native_extension")
    path = tmp_path / "python3.12" / "site-packages" / "perf_benchmark" / "_native.cpython-312-aarch64-linux-gnu.so"
    path.parent.mkdir(parents=True)
    path.write_bytes(_elf(183))
    assert checker.find_extension(tmp_path) == path
    with pytest.raises(ValueError, match="expected one"):
        checker.find_extension(tmp_path / "missing")


def test_openssl_armcap_is_set_only_when_aarch64_sve_faults(tmp_path):
    module = _load("openssl_armcap")
    environ = {}
    stamp = tmp_path / "stamp"
    assert module.configure(environ, machine="x86_64", stamp=stamp, runner=lambda: 132) is None
    assert environ == {}
    assert not stamp.exists()

    calls = {"count": 0}

    def fault():
        calls["count"] += 1
        return 132

    assert module.configure(environ, machine="aarch64", stamp=stamp, runner=fault) == "0"
    assert environ["OPENSSL_armcap"] == "0"
    assert calls["count"] == 1
    assert module.configure({}, machine="aarch64", stamp=stamp, runner=lambda: 0) == "0"
    assert calls["count"] == 1

    healthy = tmp_path / "healthy"
    assert module.configure({}, machine="aarch64", stamp=healthy, runner=lambda: 0) is None
    preserved = {"OPENSSL_armcap": "1"}
    assert module.configure(preserved, machine="aarch64", stamp=tmp_path / "other", runner=lambda: 132) == "1"
