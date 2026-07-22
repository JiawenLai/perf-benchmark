from __future__ import annotations

import random
import struct
import wave
import zlib
from pathlib import Path

from perf_benchmark.datasets.io.readers import DatasetReadError, RawRecord


ASSET_KINDS = {"rerank", "image", "audio"}


def prepare_assets(manifest: dict, source: Path) -> None:
    for _record in read_assets(manifest, source):
        pass


def read_assets(manifest: dict, source: Path):
    kind = manifest.get("kind")
    count = _integer(manifest, "count", minimum=1)
    rng = random.Random(_integer(manifest, "seed"))
    if kind == "rerank":
        documents = _object(manifest, "documents")
        low = _integer(documents, "min", minimum=1)
        high = _integer(documents, "max", minimum=low, maximum=10_000)
        length = _integer(manifest, "text_chars", minimum=1, maximum=1_000_000)
        if (high + 1) * length > 16 * 1024 * 1024:
            raise DatasetReadError("synthetic rerank row exceeds byte limit")
        for index in range(count):
            text = _text(rng, length)
            yield RawRecord(
                {
                    "id": f"synthetic-rerank-{index}",
                    "query": text,
                    "documents": [_text(rng, length) for _ in range(rng.randint(low, high))],
                },
                f"synthetic://rerank#row-{index + 1}",
            )
        return

    asset_dir = _asset_dir(manifest, source)
    config = _object(manifest, str(kind))
    if kind == "image":
        width = _integer(config, "width", minimum=1, maximum=2048)
        height = _integer(config, "height", minimum=1, maximum=2048)
        if width * height > 4_194_304:
            raise DatasetReadError("synthetic image exceeds pixel limit")
        for index in range(count):
            path = asset_dir / f"image-{index:08d}.png"
            path.write_bytes(_png(width, height, rng.randrange(256)))
            yield RawRecord(
                {
                    "id": f"synthetic-image-{index}",
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": "Describe this image."},
                                {"type": "image_url", "image_url": {"url": str(path)}},
                            ],
                        }
                    ],
                },
                f"synthetic://image#row-{index + 1}",
            )
        return

    duration_ms = _integer(config, "duration_ms", minimum=1, maximum=60_000)
    sample_rate = _integer(config, "sample_rate", minimum=1000, maximum=192_000)
    frames = duration_ms * sample_rate // 1000
    for index in range(count):
        path = asset_dir / f"audio-{index:08d}.wav"
        with wave.open(str(path), "wb") as stream:
            stream.setparams((1, 2, sample_rate, frames, "NONE", "not compressed"))
            stream.writeframes(b"\0\0" * frames)
        yield RawRecord(
            {"id": f"synthetic-audio-{index}", "audio_path": str(path), "format": "wav"},
            f"synthetic://audio#row-{index + 1}",
        )


def _asset_dir(manifest: dict, source: Path) -> Path:
    value = manifest.get("asset_dir")
    if not isinstance(value, str) or not value:
        raise DatasetReadError("asset_dir must be non-empty text")
    path = Path(value)
    path = path if path.is_absolute() else source.parent / path
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def _object(value: dict, field: str) -> dict:
    result = value.get(field)
    if not isinstance(result, dict):
        raise DatasetReadError(f"{field} must be an object")
    return result


def _integer(value: dict, field: str, *, minimum=None, maximum=None) -> int:
    result = value.get(field)
    if isinstance(result, bool) or not isinstance(result, int):
        raise DatasetReadError(f"{field} must be an integer")
    if minimum is not None and result < minimum or maximum is not None and result > maximum:
        raise DatasetReadError(f"{field} is outside the supported range")
    return result


def _text(rng: random.Random, length: int) -> str:
    alphabet = "abcdefghijklmnopqrstuvwxyz"
    return "".join(rng.choice(alphabet) for _ in range(length))


def _png(width: int, height: int, shade: int) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    scanline = b"\0" + bytes((shade, 255 - shade, shade // 2)) * width
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(scanline * height))
        + chunk(b"IEND", b"")
    )
