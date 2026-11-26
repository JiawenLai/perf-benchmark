"""Manage local datasets and tokenizers without publishing incomplete uploads."""

import asyncio
from pathlib import Path, PurePosixPath
import os
import shutil
import tempfile

from aiohttp import BodyPartReader, web
from filelock import FileLock
import orjson

from perf_benchmark.plugins.loader.hf_datasets import local_file_suffixes

MAX_BYTES = 20 * 1024**3
MAX_FILES = 10000
CHUNK = 1024 * 1024
_DATA_SUFFIXES = frozenset().union(*(local_file_suffixes(name)
                                    for name in ("json", "parquet", "arrow", "csv", "text")))


def _is_tokenizer(files):
    return bool(files & {"tokenizer.json", "tokenizer.model", "spiece.model", "vocab.txt"}
                or {"vocab.json", "merges.txt"} <= files)


def tokenizer_names(root):
    names = []
    if root.is_symlink():
        return names
    for directory, children, files in os.walk(root):
        path = Path(directory)
        children[:] = sorted(child for child in children
                             if not child.startswith(".") and not (path / child).is_symlink())
        if path != root and _is_tokenizer({name for name in files if not (path / name).is_symlink()}):
            names.append(path.relative_to(root).as_posix())
    return names


def _dataset_names(root):
    if not root.is_dir() or root.is_symlink():
        return []
    return sorted(path.name for path in root.iterdir() if not path.name.startswith(".")
                  and not path.is_symlink()
                  and (path.is_dir() or (path.is_file() and path.suffix.lower() in _DATA_SUFFIXES)))


def catalog(root, kind):
    names = tokenizer_names(root) if kind == "tokenizers" else _dataset_names(root)
    writable = not root.is_symlink() and (not root.exists() or root.is_dir())
    writable = writable and os.access(root if root.exists() else root.parent, os.W_OK | os.X_OK)
    return {"root": str(root), "items": [{"name": name} for name in names], "writable": writable}


def relative_path(name):
    if (not isinstance(name, str) or not name or not name.isprintable()
            or any(char in name for char in '\\:<>|"*?')
            or len(name.encode("utf-8")) > 1024):
        raise ValueError("请填写有效的名称或文件相对路径。")
    parts = name.split("/")
    if any(not part or part.startswith(".") or part != part.strip()
           or len(part.encode("utf-8")) > 255 for part in parts):
        raise ValueError("请填写有效的名称或文件相对路径。")
    return PurePosixPath(*parts)


def _destination(root, kind, name):
    relative = relative_path(name)
    if kind == "datasets" and len(relative.parts) != 1:
        raise ValueError("数据集名称必须是单个目录名。")
    destination = root
    for part in relative.parts:
        destination = destination / part
        if destination.is_symlink():
            raise ValueError("资源路径不能包含符号链接。")
    return destination


def _publish(root, kind, name, staged, files):
    if kind == "tokenizers":
        if not _is_tokenizer({str(file) for file in files if len(file.parts) == 1}):
            raise ValueError("未找到 Tokenizer 文件，请选择完整的 tokenizer 目录。")
    elif not any(file.suffix.lower() in _DATA_SUFFIXES for file in files):
        raise ValueError("未找到支持的数据集文件。")
    with FileLock(root / ".assets.lock", timeout=10):
        destination = _destination(root, kind, name)
        if destination.exists():
            raise web.HTTPConflict(text="已存在同名资源，请更换名称。")
        destination.parent.mkdir(parents=True, exist_ok=True)
        staged.rename(destination)


async def finish_io(operation, *args):
    pending = asyncio.create_task(asyncio.to_thread(operation, *args))
    cancelled = False
    while True:
        try:
            result = await asyncio.shield(pending)
            break
        except asyncio.CancelledError:
            if pending.cancelled():
                raise
            cancelled = True
    if cancelled:
        raise asyncio.CancelledError
    return result


async def upload(request, root, kind):
    reader = await request.multipart()
    field = await reader.next()
    if not isinstance(field, BodyPartReader) or field.name != "manifest" or field.filename is not None:
        raise ValueError("上传缺少文件清单。")
    manifest_bytes = bytearray()
    while chunk := await field.read_chunk(size=CHUNK):
        manifest_bytes.extend(chunk)
        if len(manifest_bytes) > CHUNK:
            raise ValueError("上传文件清单超过 1 MiB。")
    try:
        manifest = orjson.loads(manifest_bytes)
    except orjson.JSONDecodeError:
        raise ValueError("上传文件清单格式无效。") from None
    if not isinstance(manifest, dict) or set(manifest) != {"name", "files"} or not isinstance(manifest["files"], list):
        raise ValueError("上传文件清单格式无效。")
    if len(manifest["files"]) > MAX_FILES:
        raise web.HTTPRequestEntityTooLarge(max_size=MAX_FILES, actual_size=len(manifest["files"]),
                                            text=f"每次最多上传 {MAX_FILES} 个文件。")
    name = manifest["name"]
    paths = [relative_path(value) for value in manifest["files"]]
    if not paths or len(set(paths)) != len(paths):
        raise ValueError("请选择文件，文件路径不能重复。")
    if root.is_symlink():
        raise ValueError("资源根目录无效。")
    if _destination(root, kind, name).exists():
        raise web.HTTPConflict(text="已存在同名资源，请更换名称。")
    root.mkdir(exist_ok=True)
    staged = Path(tempfile.mkdtemp(prefix=".upload-", dir=root))
    try:
        total = 0
        for relative in paths:
            part = await reader.next()
            if not isinstance(part, BodyPartReader) or part.name != "files" or part.filename is None:
                raise ValueError("上传内容与文件清单不一致。")
            target = staged / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                while chunk := await part.read_chunk(size=CHUNK):
                    total += len(chunk)
                    if total > MAX_BYTES:
                        raise web.HTTPRequestEntityTooLarge(max_size=MAX_BYTES, actual_size=total,
                                                            text="单次上传总大小超过 20 GiB。")
                    await finish_io(stream.write, chunk)
        if await reader.next() is not None:
            raise ValueError("上传内容与文件清单不一致。")
        if not total:
            raise ValueError("请选择至少一个非空文件。")
        await finish_io(_publish, root, kind, name, staged, paths)
    finally:
        try:
            await finish_io(shutil.rmtree, staged)
        except FileNotFoundError:
            # Publishing renames the entire staging directory into place.
            if staged.exists():
                raise
    return {"name": name}


def remove(root, kind, name, remove_binding=None):
    if root.is_symlink():
        raise ValueError("资源根目录无效。")
    destination = _destination(root, kind, name)
    if not root.is_dir():
        raise web.HTTPNotFound(text="资源不存在。")
    with FileLock(root / ".assets.lock", timeout=10):
        names = tokenizer_names(root) if kind == "tokenizers" else _dataset_names(root)
        if name not in names:
            raise web.HTTPNotFound(text="资源不存在。")
        removed = Path(tempfile.mkdtemp(prefix=".removed-", dir=root))
        staged = removed / "asset"
        try:
            destination.rename(staged)
            if remove_binding is not None:
                remove_binding(name)
        except BaseException:
            if staged.exists():
                staged.rename(destination)
            removed.rmdir()
            raise
        shutil.rmtree(removed)
    return {"removed": True}
