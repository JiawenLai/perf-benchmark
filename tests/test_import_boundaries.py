from __future__ import annotations

import ast
from pathlib import Path

import pytest


PACKAGE_ROOT = Path(__file__).parents[1] / "perf_benchmark"


@pytest.mark.parametrize(
    ("layer", "forbidden"),
    [
        (
            "core",
            {"application", "config", "datasets", "engine", "protocols", "results"},
        ),
        ("datasets", {"application", "config", "engine", "protocols", "results"}),
        ("protocols", {"application", "config", "datasets", "engine", "results"}),
        ("engine", {"application", "config", "datasets", "results"}),
        ("results", {"application", "config", "datasets", "engine", "protocols"}),
    ],
)
def test_layers_do_not_import_forbidden_siblings(layer: str, forbidden: set[str]) -> None:
    violations = []
    for path in sorted((PACKAGE_ROOT / layer).glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom) or not node.module:
                continue
            parts = node.module.split(".")
            if parts[:1] == ["perf_benchmark"] and len(parts) > 1:
                imported_layer = parts[1]
                if imported_layer in forbidden:
                    violations.append(
                        f"{path.relative_to(PACKAGE_ROOT)} imports {node.module}"
                    )

    assert violations == []
