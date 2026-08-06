from __future__ import annotations

from collections.abc import Iterator, Mapping
from pathlib import Path

from perf_benchmark.datasets.io.readers import (
    ArrowReader,
    CsvReader,
    DatasetReadError,
    DirectoryReader,
    JsonDocumentReader,
    JsonlReader,
    ParquetReader,
    XlsxReader,
)


_MEDIA_TYPES = {
    "audio",
    "audio_url",
    "image",
    "image_url",
    "input_audio",
    "input_image",
    "input_video",
    "video",
    "video_url",
}
_MEDIA_VALUE_KEYS = {
    "audio_path",
    "audio_url",
    "content_ref",
    "image_url",
    "input_audio",
    "input_image",
    "input_video",
    "video_url",
}
_READERS = {
    ".arrow": ArrowReader,
    ".csv": CsvReader,
    ".json": JsonDocumentReader,
    ".jsonl": JsonlReader,
    ".parquet": ParquetReader,
    ".xlsx": XlsxReader,
}


class SourceTokenStream:
    version = "1"

    def __init__(self, source: str | Path, tokenizer, prohibited) -> None:
        self.source = Path(source).resolve()
        self.tokenizer = tokenizer
        self.prohibited = frozenset(prohibited)
        self._tokens = self._cycle()

    def take(self, count: int) -> list[int]:
        return [next(self._tokens) for _ in range(count)]

    def __iter__(self):
        return self

    def __next__(self) -> int:
        return next(self._tokens)

    def _cycle(self) -> Iterator[int]:
        while True:
            found = False
            for text in _source_text_values(self.source):
                for token in self.tokenizer.encode(text, add_special_tokens=False):
                    if token not in self.prohibited:
                        found = True
                        yield token
            if not found:
                raise DatasetReadError("source dataset contains no usable text tokens")


def iter_scalar_text_values(value: object) -> Iterator[str]:
    if isinstance(value, str):
        if value:
            yield value
        return
    if isinstance(value, Mapping):
        if value.get("type") in _MEDIA_TYPES:
            return
        for key, item in value.items():
            if str(key) in _MEDIA_VALUE_KEYS:
                continue
            yield from iter_scalar_text_values(item)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            yield from iter_scalar_text_values(item)


def _source_text_values(source: Path) -> Iterator[str]:
    for value in iter_source_records(source):
        yield from iter_scalar_text_values(value)


def iter_source_records(source: str | Path) -> Iterator[object]:
    source = Path(source).resolve()
    if source.is_dir():
        directory = DirectoryReader()
        for file in directory.source_files(source, refresh=False):
            yield from (record.value for record in _reader(file).read(file))
        return
    if source.suffix.lower() == ".txt":
        with source.open("r", encoding="utf-8") as stream:
            while chunk := stream.read(64 * 1024):
                if chunk:
                    yield chunk
        return
    yield from (record.value for record in _reader(source).read(source))


def _reader(source: Path):
    try:
        reader_type = _READERS[source.suffix.lower()]
    except KeyError as error:
        raise DatasetReadError(f"unsupported source-token dataset format: {source}") from error
    options = {"batch_rows": 1024} if reader_type in {ArrowReader, ParquetReader} else {}
    return reader_type(**options)
