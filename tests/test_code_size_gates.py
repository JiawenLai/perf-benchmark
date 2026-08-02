from __future__ import annotations

import ast
from pathlib import Path


ROOT = Path(__file__).parents[1] / "perf_benchmark"
COMPATIBILITY_CONFIG = set()
# The Trial contract deliberately keeps snapshots, commands, private adapters, and
# composition-time validation in one deep engine-owned module.
FILE_LINE_LIMITS = {
    # Strict Slot/Plugin config models replace the retired flat config families.
    "config/models.py": 603,
    "engine/load_engine.py": 1_160,
    "engine/trial.py": 539,
}


def _python_files(path: Path):
    return tuple(
        file for file in path.rglob("*.py") if "repository/tokenizer" not in file.as_posix()
    )


def _lines(path: Path) -> int:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return len(ast.unparse(tree).splitlines())


def test_production_code_size_gates() -> None:
    files = _python_files(ROOT)
    oversized = {
        str(path.relative_to(ROOT)): _lines(path)
        for path in files
        if _lines(path) > FILE_LINE_LIMITS.get(str(path.relative_to(ROOT)), 460)
    }
    core_surface = (
        *_python_files(ROOT / "core"),
        *_python_files(ROOT / "engine"),
        *_python_files(ROOT / "application"),
    )

    # The contract phase has one Trial loop; retired scheduler lanes must not grow back.
    # The budget includes the frozen preparation/scheduling/projection seams and the
    # private fact-writer/runtime adapters; per-file and package limits still prevent
    # those seams from growing duplicate execution paths.
    assert sum(map(_lines, files)) <= 11_971
    assert oversized == {}
    assert sum(map(_lines, core_surface)) <= 4_761


def test_blueprint_package_size_gates() -> None:
    config_main = tuple(
        path for path in _python_files(ROOT / "config") if path.name not in COMPATIBILITY_CONFIG
    )

    cli_main = tuple(path for path in _python_files(ROOT / "cli") if "commands" not in path.parts)

    assert sum(map(_lines, _python_files(ROOT / "datasets"))) <= 2_786
    assert sum(map(_lines, _python_files(ROOT / "protocols"))) <= 700
    assert sum(map(_lines, _python_files(ROOT / "results"))) <= 1_600
    assert sum(map(_lines, (*config_main, *cli_main))) <= 894
