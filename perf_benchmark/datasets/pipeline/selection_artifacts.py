"""Persistence helpers for frozen Selection artifacts."""

from __future__ import annotations

import hashlib
import sqlite3

from perf_benchmark.core.models import SelectionManifest


def stable_selection_hash(seed: int, unit_id: str, domain: str) -> int:
    digest = hashlib.blake2b(f"{domain}\0{seed}\0{unit_id}".encode(), digest_size=8).digest()
    return int.from_bytes(digest, byteorder="big", signed=True)


def selection_digest(connection: sqlite3.Connection, selection_id: str) -> tuple[int, str]:
    digest = hashlib.sha256()
    count = 0
    rows = connection.execute(
        "SELECT unit_id FROM selection_items WHERE selection_id = ? ORDER BY rank",
        (selection_id,),
    )
    for (unit_id,) in rows:
        digest.update(unit_id.encode())
        digest.update(b"\0")
        count += 1
    return count, digest.hexdigest()


def selection_artifact_name(run_id: str) -> str:
    return hashlib.sha256(run_id.encode()).hexdigest()[:20]


def selection_manifest_dict(manifest: SelectionManifest) -> dict[str, object]:
    return {
        "selection_id": manifest.selection_id,
        "selector_name": manifest.selector_name,
        "orderer_name": manifest.orderer_name,
        "config_json": manifest.config_json,
        "seed": manifest.seed,
        "selected_count": manifest.selected_count,
        "selected_ids_hash": manifest.selected_ids_hash,
        "database_bytes": manifest.database_bytes,
        "build_duration_s": manifest.build_duration_s,
        "selector_version": manifest.selector_version,
        "orderer_version": manifest.orderer_version,
        "plugin_bindings": [dict(item) for item in manifest.plugin_bindings],
        "selector_diagnostics": [dict(item) for item in manifest.selector_diagnostics],
    }
