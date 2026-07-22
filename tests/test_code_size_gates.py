from __future__ import annotations

import ast
from pathlib import Path


ROOT = Path(__file__).parents[1] / "perf_benchmark"
COMPATIBILITY_CONFIG = {
    "compatibility.py",
    "legacy.py",
    "legacy_cli_arguments.py",
    "legacy_synthetic.py",
    "schema_export.py",
}


def _python_files(path: Path):
    return tuple(path.rglob("*.py"))


def _lines(path: Path) -> int:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return len(ast.unparse(tree).splitlines())


def test_production_code_size_gates() -> None:
    files = _python_files(ROOT)
    oversized = {str(path.relative_to(ROOT)): _lines(path) for path in files if _lines(path) > 450}
    core_surface = (
        *_python_files(ROOT / "core"),
        *_python_files(ROOT / "engine"),
        *_python_files(ROOT / "application"),
    )

    assert sum(map(_lines, files)) <= 8_500
    assert oversized == {}
    assert sum(map(_lines, core_surface)) <= 2_105


def test_blueprint_package_size_gates() -> None:
    config_main = tuple(
        path for path in _python_files(ROOT / "config") if path.name not in COMPATIBILITY_CONFIG
    )

    assert sum(map(_lines, _python_files(ROOT / "datasets"))) <= 2_150
    assert sum(map(_lines, _python_files(ROOT / "protocols"))) <= 645
    assert sum(map(_lines, _python_files(ROOT / "results"))) <= 1_200
    assert sum(map(_lines, (*config_main, ROOT / "cli.py"))) <= 515
