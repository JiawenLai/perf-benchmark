from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).parents[1] / "perf_benchmark"
COMPATIBILITY_CONFIG = {"compatibility.py", "legacy.py", "schema_export.py"}


def _python_files(path: Path):
    return tuple(path.rglob("*.py"))


def _lines(path: Path) -> int:
    return len(path.read_text(encoding="utf-8").splitlines())


def test_production_code_size_gates() -> None:
    files = _python_files(ROOT)
    oversized = {str(path.relative_to(ROOT)): _lines(path) for path in files if _lines(path) > 600}
    core_surface = (
        *_python_files(ROOT / "core"),
        *_python_files(ROOT / "engine"),
        *_python_files(ROOT / "application"),
    )

    assert sum(map(_lines, files)) <= 12_000
    assert oversized == {}
    assert sum(map(_lines, core_surface)) <= 2_500


def test_blueprint_package_size_gates() -> None:
    config_main = tuple(
        path
        for path in _python_files(ROOT / "config")
        if path.name not in COMPATIBILITY_CONFIG
    )

    assert sum(map(_lines, _python_files(ROOT / "datasets"))) <= 3_200
    assert sum(map(_lines, _python_files(ROOT / "protocols"))) <= 850
    assert sum(map(_lines, _python_files(ROOT / "results"))) <= 4_000
    assert sum(map(_lines, (*config_main, ROOT / "cli.py"))) <= 800
