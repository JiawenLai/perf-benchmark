"""Identify local source snapshots without inventing commits for extracted trees."""

import argparse
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from cross_tool_compare import REPO, ROOTS


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    snapshots = {}
    for tool, root in {"ours": REPO, **ROOTS}.items():
        files = {}
        for path in root.rglob("*"):
            relative = path.relative_to(root)
            if any(part.startswith(".") or part in {"node_modules", "__pycache__", "target", "reports", "venv"} for part in relative.parts):
                continue
            if path.is_file() and path.suffix in {".py", ".rs", ".sql", ".toml"}:
                files[str(relative)] = hashlib.sha256(path.read_bytes()).hexdigest()
        files = dict(sorted(files.items()))
        revision = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True)
        changes = subprocess.run(["git", "-C", str(root), "status", "--porcelain"], capture_output=True, text=True)
        snapshots[tool] = {"root": str(root), "source_commit": revision.stdout.strip() if revision.returncode == 0 else None, "git_metadata_available": revision.returncode == 0, "working_tree_status": changes.stdout.splitlines() if changes.returncode == 0 else None, "source_files": files, "manifest_sha256": hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()}
    args.output.write_text(json.dumps({"captured_at": datetime.now(timezone.utc).isoformat(), "capture_phase": "after all measured experiments; per-run command files contain earlier identities where available", "snapshots": snapshots}, indent=2) + "\n")
    print(json.dumps({"output": str(args.output), "tools": {k: len(v["source_files"]) for k, v in snapshots.items()}}))


if __name__ == "__main__":
    main()
