from pathlib import Path


ROOT = Path(__file__).parents[1]


def _read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_public_docs_describe_the_current_unified_runtime() -> None:
    architecture = _read("docs/architecture.md")
    features = _read("docs/features.md")
    configuration = _read("docs/configuration.md")
    index = _read("docs/index.md")
    readme = _read("README.md")

    assert "LoadEngine.run_trial()" in architecture
    assert "ExecutionPlan" in architecture
    assert "WorkloadFeed" in architecture
    assert "Logical Request" in architecture
    assert "Attempt" in architecture
    assert "Permit" in architecture
    assert "perf-benchmark-results-v12" in features
    assert all(
        mode in features
        for mode in (
            "closed-loop",
            "open-loop",
            "historical",
            "fixed-active-sessions",
            "session-request-rate",
        )
    )
    assert "ready_selection" in configuration
    assert "ready_dispatch" not in configuration
    assert "architecture.md" in index
    assert "docs/architecture.md" in readme


def test_public_docs_are_small_and_internal_material_is_outside_docs() -> None:
    expected_public_docs = {
        "architecture.md",
        "cli.md",
        "configuration.md",
        "datasets.md",
        "features.md",
        "index.md",
        "operations.md",
        "quickstart.md",
        "results.md",
        "test-tool-design.md",
    }
    actual_public_docs = {
        path.name for path in (ROOT / "docs").glob("*.md")
    }

    assert actual_public_docs == expected_public_docs
    assert not tuple((ROOT / "docs/concepts").glob("*.md"))
    assert not tuple((ROOT / "docs/research").glob("*.md"))
    public_text = "\n".join(
        _read(f"docs/{name}") for name in expected_public_docs
    )
    assert ".agents" not in public_text
    assert "ADR" not in public_text

    total_lines = sum(
        len(_read(f"docs/{name}").splitlines())
        for name in expected_public_docs
        if name != "test-tool-design.md"
    )
    assert total_lines < 800
