"""Physical production lines, including comments and embedded SQL."""

from collections import Counter
from pathlib import Path

from perf_benchmark.plugins import create_registry


def test_core_targets_6000_and_never_exceeds_9000_physical_lines():
    root = Path(__file__).resolve().parents[2] / "perf_benchmark"
    registry = create_registry()
    concrete = {
        root.joinpath(*registry.resolve(stage, name).factory.__module__.split(".")[1:4])
        for stage in registry.STAGES
        for name in registry.names(stage)
    }
    counts = Counter()
    excluded = Counter()
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix not in {".py", ".sql", ".go"} or path.name.endswith("_test.go"):
            continue
        relative = path.relative_to(root)
        lines = len(path.read_text().splitlines())
        if relative.parts[0] == "corpus":
            excluded["corpus"] += lines
        elif any(parent in concrete for parent in path.parents):
            excluded["concrete_plugins"] += lines
        else:
            counts[relative.parts[0] if len(relative.parts) > 1 else "entrypoints"] += lines
    total = sum(counts.values())
    print(
        f"core={total} (target=6000, hard_limit=9000): "
        f"{dict(counts)}; excluded={dict(excluded)}"
    )
    assert total <= 9000, f"core={dict(counts)}, excluded={dict(excluded)}"
