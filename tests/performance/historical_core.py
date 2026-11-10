"""Verify archived core budgets without measuring the current checkout.

Run this module to reproduce the evidence from the pinned Git objects.
Use --capture to print a fresh snapshot for comparison.
"""

import argparse
import ast
from functools import cache
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
import tarfile


ROOT = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).with_name("fixtures") / "historical_core.json"
CLASSIFIER = "8a53abe577253e78ddf0984d376528ba0cda573d"
CATALOG = "c79d6c4e9558594c9f86622b1a329cee84d5f02e"
HISTORICAL_LIMIT = 11_000

# The first revision is the lock's TIP. The second is the squash commit
# containing the task's acceptance evidence, not a new performance verdict.
ACCEPTANCES = {
    "cache_salt_prefix_dual_run": (
        "3912814131a924c42dda7c6b31564db170ee9b02", "cf546068dbeaa6587674fd0472e17a6f8b5c81d2",
    ),
    "competitor_random_shared": (
        "cf546068dbeaa6587674fd0472e17a6f8b5c81d2", "c081f5e8483b1ff0ac3fd79adb42d08d701e3e5d",
    ),
    "each_normalization_live": (
        "c081f5e8483b1ff0ac3fd79adb42d08d701e3e5d", "6bef5ffe771acda9832f8ead6eec641da39b4f77",
    ),
    "fail_cancel_itl": (
        "aa0f3921536e8834b426470cfd47f1604abaf594", "04b636e9ca760876d954e43559edc5a907bc995e",
    ),
    "fail_cancel_itl_live": (
        "3e880173fd6b5fd6ed3ebafc3a288d85e5bfb068", "0f3df1030814ebb73d1fb91023fa666712b03531",
    ),
    "observation_host_evidence": (
        "539e12501305abcecd2ac2c7e6cd951412a90043", "93f7ba3904b10c25f80b48e621b896dd6d2427a4",
    ),
    "observation_live_overhead": (
        "9c42871c99cf1050087ef9ed73ff84684ad323ae", "3e880173fd6b5fd6ed3ebafc3a288d85e5bfb068",
    ),
    "observation_on_off_remeasure": (
        "8d511c8c5304fcc7543f3a3420bcb76a463c0aa6", "3912814131a924c42dda7c6b31564db170ee9b02",
    ),
    "ttft_live_causal": (
        "04b636e9ca760876d954e43559edc5a907bc995e", "c66b5a75cf2f667386d3970d8f77515eaacbe0e4",
    ),
}


def _digest(files):
    encoded = json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
    return sha256(encoded).hexdigest()


@cache
def _read_evidence():
    evidence = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert evidence["classifier_blob"] == CLASSIFIER
    assert evidence["catalog_blob"] == CATALOG
    assert evidence["soft_limit"] == HISTORICAL_LIMIT
    for digest, files in evidence["snapshots"].items():
        assert files and _digest(files) == digest
    return evidence


def assert_historical_core(task, lock_tip, *, expected_lines=None):
    baseline, acceptance = ACCEPTANCES[task]
    assert baseline == lock_tip
    evidence = _read_evidence()
    revisions = evidence["revisions"]
    assert revisions[acceptance]["parent"] == baseline

    counts = []
    for revision in (baseline, acceptance):
        tree = revisions[revision]["package_tree"]
        files = evidence["snapshots"][evidence["trees"][tree]]
        counts.append(sum(lines for _, lines in files.values()))
    before, after = counts
    assert after <= HISTORICAL_LIMIT
    assert after - before == 0
    if expected_lines is not None:
        assert after == expected_lines


def _git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=True).stdout


def _historical_classifier():
    module = ast.parse(_git("cat-file", "blob", CLASSIFIER))
    constants = {"NON_CORE", "HEAD_PATHS", "SOFT_LIMIT"}
    nodes = [
        node for node in module.body
        if (isinstance(node, ast.Assign)
            and any(isinstance(name, ast.Name) and name.id in constants for name in node.targets))
        or (isinstance(node, ast.FunctionDef) and node.name in {"_source", "_category"})
    ]
    # Execute only the literal rules and pure path classifiers from the pinned blob.
    rules = {}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), CLASSIFIER, "exec"), rules)
    return rules


def _historical_plugins():
    module = ast.parse(_git("cat-file", "blob", CATALOG))
    registry = next(node for node in module.body
                    if isinstance(node, ast.FunctionDef) and node.name == "create_registry")
    return {
        Path("plugins", node.module, alias.name)
        for node in registry.body if isinstance(node, ast.ImportFrom) and node.level == 1
        for alias in node.names
    }


def _capture_core(revision, tree, rules, concrete):
    blobs = {}
    for entry in _git("ls-tree", "-rz", tree).decode().split("\0"):
        if entry:
            metadata, name = entry.split("\t", 1)
            blobs[name] = metadata.split()[2]
    archive_bytes = _git("archive", revision, "perf_benchmark")
    with tarfile.open(fileobj=BytesIO(archive_bytes)) as archive:
        files = {}
        for member in archive.getmembers():
            path = Path(member.name).relative_to("perf_benchmark")
            if not member.isfile() or not rules["_source"](path):
                continue
            # The historical baseline's moved-path overrides do not apply to
            # any of these trees. Fail loudly if a new revision changes that.
            assert path.as_posix() not in rules["HEAD_PATHS"]
            if rules["_category"](path, concrete) == "core":
                source = archive.extractfile(member)
                assert source is not None
                with source:
                    files[path.as_posix()] = [blobs[path.as_posix()], len(source.read().decode().splitlines())]
    return files


def capture_evidence():
    rules = _historical_classifier()
    concrete = _historical_plugins()
    revisions, trees, snapshots = {}, {}, {}
    for revision in sorted({revision for pair in ACCEPTANCES.values() for revision in pair}):
        tree, classifier, catalog = _git(
            "rev-parse", f"{revision}:perf_benchmark", f"{revision}:tests/core/test_code_size.py",
            f"{revision}:perf_benchmark/plugins/__init__.py",
        ).decode().splitlines()
        assert (classifier, catalog) == (CLASSIFIER, CATALOG)
        header = _git("cat-file", "commit", revision).decode().split("\n\n", 1)[0]
        parent = next(line.removeprefix("parent ") for line in header.splitlines() if line.startswith("parent "))
        revisions[revision] = {"package_tree": tree, "parent": parent}
        if tree not in trees:
            files = _capture_core(revision, tree, rules, concrete)
            digest = _digest(files)
            trees[tree] = digest
            snapshots[digest] = files
    for baseline, acceptance in ACCEPTANCES.values():
        assert revisions[acceptance]["parent"] == baseline
    return {"classifier_blob": CLASSIFIER, "catalog_blob": CATALOG, "soft_limit": rules["SOFT_LIMIT"],
            "revisions": revisions, "trees": trees, "snapshots": snapshots}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", action="store_true")
    args = parser.parse_args()
    captured = capture_evidence()
    if args.capture:
        print(json.dumps(captured, sort_keys=True, indent=2))
    else:
        assert captured == _read_evidence(), "pinned Git objects do not match the checked-in historical evidence"
        print(f"Verified {len(ACCEPTANCES)} historical pairs across {len(captured['trees'])} source trees")
