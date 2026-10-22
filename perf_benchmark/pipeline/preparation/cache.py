"""Immutable, device-local prepared inputs shared by independent Runs."""

import asyncio
import hashlib
from importlib.metadata import version
import inspect
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from platformdirs import user_cache_path
import pyarrow as pa
import pyarrow.compute as pc

from perf_benchmark.core.tokenization import tokenizer_assets
from perf_benchmark.pipeline.contracts.selector import SELECTED_SCHEMA
from perf_benchmark.pipeline.resources import finish_task


FORMAT_VERSION = 1
_FILES = ("selected.arrow", "payloads.blob")


async def in_worker(function, *args):
    return await finish_task(asyncio.create_task(asyncio.to_thread(function, *args)))


def cache_root():
    return user_cache_path("perf-benchmark") / "prepared" / f"v{FORMAT_VERSION}"


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _python_files(root):
    for directory, subdirs, names in os.walk(root):
        subdirs[:] = [name for name in subdirs if name not in {"target", "__pycache__"}]
        yield from (Path(directory) / name for name in names if name.endswith(".py"))


def cache_key(ctx, source):
    from datasets.fingerprint import Hasher

    bindings = [ctx.binding(stage) for stage in ("loader", "normalization", "selector")]
    package = Path(__file__).resolve().parents[2]
    files = set(_python_files(package))
    for binding in bindings:
        implementation = Path(inspect.getfile(type(binding.plugin))).resolve()
        if not implementation.is_relative_to(package):
            files.update(_python_files(implementation.parent))
    tokenizer = bindings[1].plugin.tokenizer_path
    identity = {
        "format": FORMAT_VERSION, "source": source.fingerprint,
        "schema": hashlib.sha256(source.schema.serialize()).hexdigest(),
        "base_dir": str(ctx.base_dir.resolve()), "seed": ctx.seed,
        "tool_content": getattr(ctx, "tool_content", "send"),
        "stages": [{"name": binding.name, "settings": Hasher.hash(binding.settings),
                    "implementation": f"{type(binding.plugin).__module__}.{type(binding.plugin).__qualname__}"}
                   for binding in bindings],
        "tokenizer": tokenizer_assets(tokenizer, base_dir=ctx.base_dir) if tokenizer else None,
        "code": [(str(path), _digest(path)) for path in sorted(files)],
        "python": list(sys.version_info[:3]),
        "dependencies": {name: version(name) for name in
                         ("datasets", "pyarrow", "duckdb", "transformers", "tokenizers")},
    }
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()


class PreparedCache:
    def __init__(self, key):
        self.path = cache_root() / key

    def read(self):
        """Return validated metadata; an incomplete or corrupt entry is a miss."""
        if not self.path.exists():
            return None
        try:
            manifest = json.loads((self.path / "manifest.json").read_text())
            if (manifest["format"] != FORMAT_VERSION or manifest["key"] != self.path.name
                    or manifest["files"] != {name: _digest(self.path / name) for name in _FILES}):
                return None
            counts = manifest["counts"]
            if (not isinstance(counts, dict) or not {"source_rows", "selected", "selected_turns"} <= counts.keys()
                    or any(not isinstance(key, str) or type(value) is not int or value < 0
                           for key, value in counts.items())):
                return None
            with pa.OSFile(str(self.path / "selected.arrow"), "rb") as stream:
                reader = pa.ipc.open_file(stream)
                if not reader.schema.equals(SELECTED_SCHEMA):
                    return None
                batches = tuple(reader.get_batch(index) for index in range(reader.num_record_batches))
            self._validate(batches, counts, (self.path / "payloads.blob").stat().st_size)
            return batches, counts
        except (OSError, ValueError, TypeError, KeyError, pa.ArrowException):
            return None

    @staticmethod
    def _validate(batches, counts, size):
        table = pa.Table.from_batches(batches, schema=SELECTED_SCHEMA)
        ordinals = pc.unique(table["session_ordinal"])
        if (not table.num_rows or table.num_rows != counts["selected_turns"]
                or ordinals.null_count or len(ordinals) != counts["selected"]
                or pc.min_max(ordinals).as_py() != {"min": 0, "max": counts["selected"] - 1}):
            raise ValueError("invalid cached preparation counts")
        for name in ("request", "recorded_response", "extra_headers"):
            offset, length = (table[f"{name}_payload_{part}"] for part in ("offset", "bytes"))
            invalid = pc.or_(pc.less(offset, 0), pc.less(length, 0))
            invalid = pc.or_(invalid, pc.greater(length, pc.subtract(size, offset)))
            if ((name == "request" and offset.null_count)
                    or not offset.is_null().equals(length.is_null()) or pc.any(invalid).as_py()):
                raise ValueError("invalid cached payload reference")

    def publish(self, payloads, batches, counts, cancellation):
        with tempfile.TemporaryDirectory(prefix=".preparing-", dir=self.path.parent) as temporary:
            staged = Path(temporary)
            payloads.export(staged / "payloads.blob")
            with pa.OSFile(str(staged / "selected.arrow"), "wb") as stream:
                with pa.ipc.new_file(stream, SELECTED_SCHEMA) as writer:
                    for batch in batches:
                        writer.write_batch(batch)
            manifest = {"format": FORMAT_VERSION, "key": self.path.name, "counts": dict(counts),
                        "files": {name: _digest(staged / name) for name in _FILES}}
            (staged / "manifest.json").write_text(json.dumps(manifest, sort_keys=True))
            if cancellation.is_cancelled():
                return
            if self.path.exists():
                shutil.rmtree(self.path)
            staged.rename(self.path)
