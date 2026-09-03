"""Physical production lines, including comments and embedded SQL."""

from collections import Counter
from pathlib import Path

from perf_benchmark.plugins import create_registry


def test_core_stays_within_6000_physical_lines():
    root = Path(__file__).resolve().parents[2] / "perf_benchmark"
    registry = create_registry()
    concrete = {
        root.joinpath(*registry.resolve(stage, name).entrypoint.__module__.split(".")[1:4])
        for stage in registry.STAGES
        for name in registry.names(stage)
    }
    counts = Counter()
    excluded = Counter()
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix not in {".py", ".sql"}:
            continue
        relative = path.relative_to(root)
        lines = len(path.read_text().splitlines())
        if relative.parts[0] == "dataset_tools":
            excluded["dataset_tools"] += lines
        elif any(parent in concrete for parent in path.parents):
            excluded["concrete_plugins"] += lines
        else:
            counts[relative.parts[0] if len(relative.parts) > 1 else "entrypoints"] += lines
    print(f"core={sum(counts.values())}: {dict(counts)}; excluded={dict(excluded)}")
    assert sum(counts.values()) <= 6000, f"core={dict(counts)}, excluded={dict(excluded)}"
