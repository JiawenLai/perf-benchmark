"""Enable HBM in an installed Ascend NPU Exporter's metric configuration."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import tempfile


def enable_hbm(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected a regular metricConfiguration.json file")
    original = path.read_bytes()
    text = original.decode("utf-8")
    config = json.loads(text)
    if not isinstance(config, list):
        raise ValueError("Expected the exporter's list of metric groups")
    groups = [group for group in config if isinstance(group, dict) and group.get("metricsGroup") == "hbm"]
    if len(groups) != 1 or groups[0].get("state") not in ("ON", "OFF"):
        raise ValueError("Expected exactly one hbm metric group with state ON or OFF")
    if groups[0]["state"] == "ON":
        return None

    blocks = re.findall(r'\{[^{}]*"metricsGroup"\s*:\s*"hbm"[^{}]*\}', text)
    if len(blocks) != 1:
        raise ValueError("Could not locate the hbm metric group in the exporter configuration")
    block, count = re.subn(r'("state"\s*:\s*)"OFF"', r'\1"ON"', blocks[0])
    updated = text.replace(blocks[0], block, 1)
    groups[0]["state"] = "ON"
    if count != 1 or json.loads(updated) != config:
        raise ValueError("Could not update only the hbm state")

    with tempfile.NamedTemporaryFile(prefix=f".{path.name}.before-hbm-", delete=False, dir=path.parent) as file:
        backup = Path(file.name)
        file.write(original)
    metadata = path.stat()
    shutil.copystat(path, backup)
    os.chown(backup, metadata.st_uid, metadata.st_gid)
    with tempfile.NamedTemporaryFile(prefix=f".{path.name}.hbm-", delete=False, dir=path.parent) as file:
        staged = Path(file.name)
    try:
        shutil.copystat(path, staged)
        os.chown(staged, metadata.st_uid, metadata.st_gid)
        with staged.open("wb") as file:
            file.write(updated.encode("utf-8"))
            file.flush()
            os.fsync(file.fileno())
        if path.read_bytes() != original:
            raise ValueError("Exporter configuration changed while enabling HBM")
        staged.replace(path)
    finally:
        if staged.exists():
            staged.unlink()
    return backup


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, help="metricConfiguration.json used by the installed exporter")
    try:
        backup = enable_hbm(parser.parse_args().config)
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from None
    print(f"HBM enabled. Previous configuration: {backup}" if backup else "HBM is already enabled.")
