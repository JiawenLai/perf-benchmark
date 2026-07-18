from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).parents[1] / "perf_benchmark"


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
        ROOT / "application.py",
    )

    assert sum(map(_lines, files)) <= 12_000
    assert oversized == {}
    assert sum(map(_lines, core_surface)) <= 2_500
