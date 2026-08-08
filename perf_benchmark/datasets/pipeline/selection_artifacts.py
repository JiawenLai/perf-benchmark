# Persistence helpers for frozen Selection artifacts.

from __future__ import annotations

import hashlib
from typing import Any

from perf_benchmark.core.models import SelectionManifest


def selection_digest(connection: Any, selection_id: str) -> tuple[int, str]:
    digest = hashlib.sha256()
    count = 0
    rows = connection.execute(
        "SELECT unit_id FROM selection_items WHERE selection_id = ? ORDER BY rank",
        (selection_id,),
    )
    while batch := rows.fetchmany(512):
        for (unit_id,) in batch:
            digest.update(str(unit_id).encode())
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
