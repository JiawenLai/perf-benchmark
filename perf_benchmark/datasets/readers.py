from __future__ import annotations

import csv
import json
import re
import random
from importlib.metadata import PackageNotFoundError, version
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import ijson


class DatasetReadError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class RawRecord:
    value: object
    source_ref: str


class JsonlReader:
    name = "jsonl"
    version = "1"

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        with path.open("r", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, start=1):
                if not line.strip():
                    continue
                try:
                    value = json.loads(line)
                except json.JSONDecodeError as error:
                    raise DatasetReadError(
                        f"failed to decode {path} line {line_number}: {error.msg}"
                    ) from error
                yield RawRecord(value=value, source_ref=f"{path}:{line_number}")


class JsonArrayReader:
    name = "json-array"
    version = "1"

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        with path.open("rb") as stream:
            try:
                for index, value in enumerate(ijson.items(stream, "item")):
                    yield RawRecord(value=value, source_ref=f"{path}:$[{index}]")
            except (ijson.JSONError, ValueError) as error:
                raise DatasetReadError(f"failed to decode {path}: {error}") from error


class JsonObjectReader:
    name = "json-object"
    version = "1"

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        with path.open("rb") as stream:
            try:
                for key, value in ijson.kvitems(stream, ""):
                    reference = f"{path}:$[{json.dumps(key, ensure_ascii=False)}]"
                    yield RawRecord({"key": key, "value": value}, reference)
            except (ijson.JSONError, ValueError) as error:
                raise DatasetReadError(f"failed to decode {path}: {error}") from error


class JsonObjectArrayReader:
    name = "json-object-arrays"
    version = "1"
    _SCALAR_EVENTS = {"string", "number", "boolean", "null"}

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        with path.open("rb") as stream:
            try:
                yield from self._read_events(path, ijson.parse(stream))
            except DatasetReadError:
                raise
            except (ijson.JSONError, ValueError) as error:
                raise DatasetReadError(f"failed to decode {path}: {error}") from error

    def _read_events(self, path: Path, events) -> Iterator[RawRecord]:
        started = False
        ended = False
        key: str | None = None
        item_index = 0
        in_array = False
        for _, event, value in events:
            if not started:
                if event != "start_map":
                    raise DatasetReadError(f"expected a top-level object: {path}")
                started = True
                continue
            if ended:
                raise DatasetReadError(f"unexpected data after top-level object: {path}")
            if in_array:
                if event == "end_array":
                    in_array = False
                    key = None
                elif event in self._SCALAR_EVENTS:
                    reference = (
                        f"{path}:$[{json.dumps(key, ensure_ascii=False)}][{item_index}]"
                    )
                    yield RawRecord({"key": key, "value": value}, reference)
                    item_index += 1
                else:
                    raise DatasetReadError(
                        f"object array items must be scalar values: {path}"
                    )
                continue
            if key is not None:
                if event != "start_array":
                    raise DatasetReadError(f"object values must be arrays: {path}")
                in_array = True
                continue
            if event == "map_key":
                key = str(value)
                item_index = 0
            elif event == "end_map":
                ended = True
            else:
                raise DatasetReadError(f"invalid top-level object structure: {path}")
        if not started or not ended:
            raise DatasetReadError(f"incomplete top-level object: {path}")


class JsonDocumentReader:
    name = "json-document"
    version = "1"

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        root = _json_root(path)
        if root == b"[":
            yield from JsonArrayReader().read(path)
            return
        if root != b"{":
            raise DatasetReadError(f"JSON document must contain an object or array: {path}")
        with path.open("rb") as stream:
            try:
                values = ijson.items(stream, "")
                value = next(values)
                yield RawRecord(value, f"{path}:$")
                if next(values, None) is not None:
                    raise DatasetReadError(f"multiple JSON roots found: {path}")
            except DatasetReadError:
                raise
            except (ijson.JSONError, StopIteration, ValueError) as error:
                raise DatasetReadError(f"failed to decode {path}: {error}") from error


class DirectoryReader:
    name = "directory"
    version = "1"
    _SUPPORTED = {".json", ".jsonl", ".csv", ".xlsx", ".parquet", ".arrow"}

    def __init__(self, *, batch_rows: int = 1024) -> None:
        self.batch_rows = batch_rows

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        if not path.is_dir():
            raise DatasetReadError(f"dataset directory does not exist: {path}")
        files = sorted(
            (
                item
                for item in path.iterdir()
                if item.is_file() and item.suffix.lower() in self._SUPPORTED
            ),
            key=_directory_sort_key,
        )
        if not files:
            raise DatasetReadError(f"no supported dataset files found: {path}")
        for file in files:
            suffix = file.suffix.lower()
            if suffix == ".json":
                reader = JsonDocumentReader()
            elif suffix == ".jsonl":
                reader = JsonlReader()
            elif suffix == ".csv":
                reader = CsvReader()
            elif suffix == ".xlsx":
                reader = XlsxReader()
            elif suffix == ".parquet":
                reader = ParquetReader(batch_rows=self.batch_rows)
            else:
                reader = ArrowReader(batch_rows=self.batch_rows)
            yield from reader.read(file)


def _json_root(path: Path) -> bytes:
    with path.open("rb") as stream:
        while byte := stream.read(1):
            if not byte.isspace():
                return byte
    raise DatasetReadError(f"JSON document is empty: {path}")


def _directory_sort_key(path: Path) -> tuple[int, int, str]:
    runs = re.findall(r"\d+", path.stem)
    if not runs:
        return (1, 0, path.name)
    return (0, int(max(runs, key=len)), path.name)


class CsvReader:
    name = "csv"
    version = "1"

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        with path.open("r", encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            if not reader.fieldnames:
                raise DatasetReadError(f"CSV has no header: {path}")
            for line_number, row in enumerate(reader, start=2):
                yield RawRecord(dict(row), f"{path}:{line_number}")


class XlsxReader:
    name = "xlsx"
    version = "1"

    def __init__(self, *, sheet_name: str | None = None) -> None:
        self.sheet_name = sheet_name

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        try:
            import openpyxl
        except ImportError as error:
            raise RuntimeError("XLSX support requires the datasets extra") from error
        path = Path(source)
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            sheet = (
                workbook[self.sheet_name]
                if self.sheet_name is not None
                else workbook.active
            )
            rows = sheet.iter_rows(values_only=True)
            header_row = next(rows, None)
            if header_row is None:
                raise DatasetReadError(f"XLSX sheet is empty: {path}")
            headers = tuple(str(value) if value is not None else "" for value in header_row)
            if any(not value for value in headers) or len(set(headers)) != len(headers):
                raise DatasetReadError(f"XLSX header must be non-empty and unique: {path}")
            for row_number, values in enumerate(rows, start=2):
                yield RawRecord(
                    dict(zip(headers, values)),
                    f"{path}:{sheet.title}!{row_number}",
                )
        finally:
            workbook.close()


class ParquetReader:
    name = "parquet"
    version = "1"

    def __init__(self, *, batch_rows: int = 1024) -> None:
        if batch_rows <= 0:
            raise ValueError("Parquet batch_rows must be positive")
        self.batch_rows = batch_rows
        self.max_batch_rows_seen = 0

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        try:
            import pyarrow.parquet as parquet
        except ImportError as error:
            raise RuntimeError("Parquet support requires the datasets extra") from error
        path = Path(source)
        files = sorted(path.glob("*.parquet")) if path.is_dir() else [path]
        if not files:
            raise DatasetReadError(f"no Parquet files found: {path}")
        for file in files:
            row_number = 0
            for batch in parquet.ParquetFile(file).iter_batches(
                batch_size=self.batch_rows
            ):
                self.max_batch_rows_seen = max(
                    self.max_batch_rows_seen, batch.num_rows
                )
                for row in _batch_rows(batch):
                    row_number += 1
                    yield RawRecord(row, f"{file}:row-{row_number}")


class ArrowReader:
    name = "arrow"
    version = "1"

    def __init__(self, *, batch_rows: int = 1024) -> None:
        if batch_rows <= 0:
            raise ValueError("Arrow batch_rows must be positive")
        self.batch_rows = batch_rows
        self.max_batch_rows_seen = 0

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        try:
            import pyarrow as arrow
            import pyarrow.ipc as ipc
        except ImportError as error:
            raise RuntimeError("Arrow support requires the datasets extra") from error
        path = Path(source)
        files = sorted(path.glob("*.arrow")) if path.is_dir() else [path]
        if not files:
            raise DatasetReadError(f"no Arrow files found: {path}")
        for file in files:
            row_number = 0
            with arrow.memory_map(str(file), "r") as stream:
                try:
                    reader = ipc.open_stream(stream)
                    batches = iter(reader)
                except arrow.ArrowInvalid:
                    stream.seek(0)
                    reader = ipc.open_file(stream)
                    batches = (
                        reader.get_batch(index)
                        for index in range(reader.num_record_batches)
                    )
                for batch in batches:
                    for offset in range(0, batch.num_rows, self.batch_rows):
                        bounded = batch.slice(offset, self.batch_rows)
                        self.max_batch_rows_seen = max(
                            self.max_batch_rows_seen, bounded.num_rows
                        )
                        for row in _batch_rows(bounded):
                            row_number += 1
                            yield RawRecord(row, f"{file}:row-{row_number}")


class HuggingFaceReader:
    name = "huggingface"
    version = "1"
    _MAX_MANIFEST_BYTES = 64 * 1024

    def __init__(self, *, loader=None) -> None:
        self._loader = loader

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        if path.stat().st_size > self._MAX_MANIFEST_BYTES:
            raise DatasetReadError(f"HuggingFace source manifest is too large: {path}")
        try:
            with path.open("r", encoding="utf-8") as stream:
                manifest = json.load(stream)
        except json.JSONDecodeError as error:
            raise DatasetReadError(
                f"failed to decode HuggingFace source manifest {path}: {error.msg}"
            ) from error
        if not isinstance(manifest, dict):
            raise DatasetReadError("HuggingFace source manifest must be an object")
        dataset = _manifest_text(manifest, "dataset")
        split = _manifest_text(manifest, "split")
        revision = _manifest_text(manifest, "revision")
        subset = manifest.get("subset")
        if subset is not None and (not isinstance(subset, str) or not subset):
            raise DatasetReadError("HuggingFace manifest subset must be non-empty text")
        loader = self._loader or _huggingface_loader()
        options = {
            "split": split,
            "revision": revision,
            "streaming": True,
        }
        rows = (
            loader(dataset, subset, **options)
            if subset is not None
            else loader(dataset, **options)
        )
        source_name = f"hf://{dataset}/{subset or '-'}/{split}@{revision}"
        for index, row in enumerate(rows, start=1):
            yield RawRecord(row, f"{source_name}#row-{index}")


class SyntheticTokenReader:
    name = "synthetic-token"
    _MAX_MANIFEST_BYTES = 64 * 1024

    def __init__(self, *, loader=None, backend_version: str | None = None) -> None:
        self._loader = loader
        if backend_version is None:
            try:
                backend_version = version("transformers")
            except PackageNotFoundError:
                backend_version = "injected"
        self.version = f"2:{backend_version}"
        self.generated_count = 0

    def prepare_source(self, source: str | Path) -> None:
        path = Path(source)
        manifest = _small_json_object(path, self._MAX_MANIFEST_BYTES)
        if manifest.get("kind") in {"image", "audio"}:
            from perf_benchmark.datasets.synthetic_assets import prepare_assets

            prepare_assets(manifest, path)

    def source_dependencies(self, source: str | Path) -> tuple[Path, ...]:
        path = Path(source)
        manifest = _small_json_object(path, self._MAX_MANIFEST_BYTES)
        corpus = manifest.get("corpus")
        if corpus is None:
            return ()
        if not isinstance(corpus, dict):
            raise DatasetReadError("synthetic corpus must be an object")
        return (_referenced_path(path, corpus, "path"),)

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        manifest = _small_json_object(path, self._MAX_MANIFEST_BYTES)
        count = _positive_integer(manifest, "count")
        seed = _integer_field(manifest, "seed")
        kind = manifest.get("kind", "chat")
        if kind != "chat":
            from perf_benchmark.datasets.synthetic_assets import ASSET_KINDS, read_assets

            if kind not in ASSET_KINDS:
                raise DatasetReadError(f"unsupported synthetic kind: {kind!r}")
            self.generated_count = 0
            for record in read_assets(manifest, path):
                self.generated_count += 1
                yield record
            return
        input_distribution = _token_distribution(manifest, "input_tokens")
        output_distribution = _token_distribution(manifest, "output_tokens")
        prefix_length = _non_negative_integer(manifest, "shared_prefix_tokens")
        if prefix_length > input_distribution.minimum:
            raise DatasetReadError(
                "shared_prefix_tokens must not exceed minimum input tokens"
            )
        tokenizer_config = manifest.get("tokenizer")
        if not isinstance(tokenizer_config, dict):
            raise DatasetReadError("synthetic tokenizer must be an object")
        model = _manifest_text(tokenizer_config, "model")
        revision = _manifest_text(tokenizer_config, "revision")
        trust_remote_code = tokenizer_config.get("trust_remote_code", False)
        if not isinstance(trust_remote_code, bool):
            raise DatasetReadError("trust_remote_code must be boolean")
        loader = self._loader or _synthetic_tokenizer_loader()
        tokenizer = loader(
            model,
            revision=revision,
            trust_remote_code=trust_remote_code,
        )
        prohibited = set(tokenizer.all_special_ids)
        allowed = tuple(
            token for token in range(tokenizer.vocab_size) if token not in prohibited
        )
        if not allowed:
            raise DatasetReadError("tokenizer has no non-special tokens")
        rng = random.Random(seed)
        corpus_config = manifest.get("corpus")
        corpus = (
            None
            if corpus_config is None
            else _CorpusTokens.from_manifest(path, corpus_config, tokenizer, prohibited)
        )
        prefix = (
            corpus.take(prefix_length)
            if corpus is not None
            else [rng.choice(allowed) for _ in range(prefix_length)]
        )
        self.generated_count = 0
        conversations = manifest.get("conversations")
        if conversations is not None:
            yield from self._read_conversations(
                path,
                model,
                revision,
                count,
                conversations,
                input_distribution,
                output_distribution,
                tokenizer,
                allowed,
                rng,
                prefix,
                corpus,
            )
            return
        for index in range(count):
            target_input = input_distribution.sample(rng)
            prompt, actual_input = _synthetic_text(
                tokenizer, target_input, prefix, allowed, rng, corpus
            )
            output_tokens = output_distribution.sample(rng)
            self.generated_count += 1
            yield RawRecord(
                {
                    "id": f"synthetic-{index}",
                    "messages": [{"role": "user", "content": prompt}],
                    "usage": {
                        "prompt_tokens": actual_input,
                        "completion_tokens": output_tokens,
                    },
                },
                f"synthetic://{model}@{revision}#row-{index + 1}",
            )

    def _read_conversations(
        self,
        source,
        model,
        revision,
        count,
        config,
        input_distribution,
        output_distribution,
        tokenizer,
        allowed,
        rng,
        prefix,
        corpus,
    ):
        if not isinstance(config, dict):
            raise DatasetReadError("conversations must be an object")
        turns = _token_distribution({"turns": config.get("turns")}, "turns")
        context = config.get("context", "recorded")
        if context not in {"recorded", "incremental"}:
            raise DatasetReadError("conversation context must be recorded or incremental")
        think_time_ms = config.get("think_time_ms", 0)
        if (
            isinstance(think_time_ms, bool)
            or not isinstance(think_time_ms, (int, float))
            or think_time_ms < 0
        ):
            raise DatasetReadError("think_time_ms must be non-negative")
        for conversation_index in range(count):
            history: list[dict[str, str]] = []
            history_tokens = 0
            created = float(conversation_index * 1000)
            for turn_index in range(turns.sample(rng)):
                input_target = input_distribution.sample(rng)
                prompt, input_tokens = _synthetic_text(
                    tokenizer, input_target, prefix, allowed, rng, corpus
                )
                user = {"role": "user", "content": prompt}
                messages = [*history, user] if context == "recorded" else [user]
                output_target = output_distribution.sample(rng)
                output, output_tokens = _synthetic_text(
                    tokenizer, output_target, (), allowed, rng, corpus
                )
                completed = created + 0.01
                self.generated_count += 1
                yield RawRecord(
                    {
                        "id": f"synthetic-c{conversation_index}-t{turn_index}",
                        "conversation_id": f"synthetic-c{conversation_index}",
                        "token_name": f"synthetic-user-{conversation_index}",
                        "created": created,
                        "completed": completed,
                        "messages": messages,
                        "usage": {
                            "prompt_tokens": input_tokens
                            + (history_tokens if context == "recorded" else 0),
                            "completion_tokens": output_target,
                        },
                    },
                    f"synthetic://{model}@{revision}#conversation-"
                    f"{conversation_index + 1}/turn-{turn_index + 1}",
                )
                history.extend((user, {"role": "assistant", "content": output}))
                history_tokens += input_tokens + output_tokens
                created = completed + float(think_time_ms) / 1000


@dataclass(frozen=True, slots=True)
class _TokenDistribution:
    kind: str
    minimum: int
    maximum: int
    values: tuple[int, ...] = ()
    weights: tuple[float, ...] = ()

    def sample(self, rng: random.Random) -> int:
        if self.kind == "constant":
            return self.minimum
        if self.kind == "custom":
            return rng.choices(self.values, weights=self.weights, k=1)[0]
        return rng.randint(self.minimum, self.maximum)


class _CorpusTokens:
    def __init__(self, path: Path, chunk_chars: int, tokenizer, prohibited) -> None:
        self.path = path
        self.chunk_chars = chunk_chars
        self.tokenizer = tokenizer
        self.prohibited = prohibited
        self.tokens = self._cycle()

    @classmethod
    def from_manifest(cls, source: Path, config, tokenizer, prohibited):
        if not isinstance(config, dict):
            raise DatasetReadError("synthetic corpus must be an object")
        path = _referenced_path(source, config, "path")
        chunk_chars = config.get("chunk_chars", 64 * 1024)
        if isinstance(chunk_chars, bool) or not isinstance(chunk_chars, int) or chunk_chars <= 0:
            raise DatasetReadError("corpus chunk_chars must be a positive integer")
        return cls(path, chunk_chars, tokenizer, prohibited)

    def take(self, count: int) -> list[int]:
        return [next(self.tokens) for _ in range(count)]

    def _cycle(self):
        while True:
            found = False
            with self.path.open("r", encoding="utf-8") as stream:
                while chunk := stream.read(self.chunk_chars):
                    for token in self.tokenizer.encode(
                        chunk, add_special_tokens=False
                    ):
                        if token not in self.prohibited:
                            found = True
                            yield token
            if not found:
                raise DatasetReadError("synthetic corpus contains no usable tokens")


def _batch_rows(batch):
    names = batch.schema.names
    columns = [batch.column(index) for index in range(batch.num_columns)]
    for row_index in range(batch.num_rows):
        yield {
            name: columns[column_index][row_index].as_py()
            for column_index, name in enumerate(names)
        }


def _manifest_text(manifest: dict, field: str) -> str:
    value = manifest.get(field)
    if not isinstance(value, str) or not value:
        raise DatasetReadError(
            f"HuggingFace manifest {field} must be non-empty text"
        )
    return value


def _huggingface_loader():
    try:
        from datasets import load_dataset
    except ImportError as error:
        raise RuntimeError(
            "HuggingFace sources require the huggingface extra"
        ) from error
    return load_dataset


def _synthetic_tokenizer_loader():
    try:
        from transformers import AutoTokenizer
    except ImportError as error:
        raise RuntimeError(
            "synthetic token sources require the tokenizers extra"
        ) from error
    return AutoTokenizer.from_pretrained


def _small_json_object(path: Path, max_bytes: int) -> dict:
    if path.stat().st_size > max_bytes:
        raise DatasetReadError(f"source manifest is too large: {path}")
    try:
        with path.open("r", encoding="utf-8") as stream:
            value = json.load(stream)
    except json.JSONDecodeError as error:
        raise DatasetReadError(f"failed to decode source manifest {path}") from error
    if not isinstance(value, dict):
        raise DatasetReadError("source manifest must be an object")
    return value


def _range(manifest: dict, field: str) -> tuple[int, int]:
    value = manifest.get(field)
    if not isinstance(value, dict):
        raise DatasetReadError(f"{field} must be an object")
    minimum = _positive_integer(value, "min")
    maximum = _positive_integer(value, "max")
    if maximum < minimum:
        raise DatasetReadError(f"{field}.max must not be below min")
    return minimum, maximum


def _token_distribution(manifest: dict, field: str) -> _TokenDistribution:
    value = manifest.get(field)
    if not isinstance(value, dict):
        raise DatasetReadError(f"{field} must be an object")
    kind = value.get("distribution", "uniform")
    if kind == "uniform":
        minimum, maximum = _range(manifest, field)
        return _TokenDistribution(kind, minimum, maximum)
    if kind == "constant":
        constant = _positive_integer(value, "value")
        return _TokenDistribution(kind, constant, constant)
    if kind != "custom":
        raise DatasetReadError(f"unsupported {field} distribution: {kind!r}")
    items = value.get("values")
    if not isinstance(items, list) or not items:
        raise DatasetReadError(f"{field}.values must be a non-empty list")
    values: list[int] = []
    weights: list[float] = []
    for item in items:
        if not isinstance(item, dict):
            raise DatasetReadError(f"{field}.values items must be objects")
        sample = _positive_integer(item, "value")
        weight = item.get("weight")
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or weight <= 0:
            raise DatasetReadError(f"{field} custom weights must be positive numbers")
        values.append(sample)
        weights.append(float(weight))
    return _TokenDistribution(
        kind, min(values), max(values), tuple(values), tuple(weights)
    )


def _referenced_path(source: Path, config: dict, field: str) -> Path:
    value = config.get(field)
    if not isinstance(value, str) or not value:
        raise DatasetReadError(f"{field} must be non-empty text")
    path = Path(value)
    resolved = path.resolve() if path.is_absolute() else (source.parent / path).resolve()
    if not resolved.is_file():
        raise DatasetReadError(f"referenced file does not exist: {resolved}")
    return resolved


def _positive_integer(value: dict, field: str) -> int:
    result = _integer_field(value, field)
    if result <= 0:
        raise DatasetReadError(f"{field} must be positive")
    return result


def _non_negative_integer(value: dict, field: str) -> int:
    result = _integer_field(value, field)
    if result < 0:
        raise DatasetReadError(f"{field} must not be negative")
    return result


def _integer_field(value: dict, field: str) -> int:
    result = value.get(field)
    if isinstance(result, bool) or not isinstance(result, int):
        raise DatasetReadError(f"{field} must be an integer")
    return result


def _exact_prompt(tokenizer, token_ids, target, allowed, rng):
    adjusted = list(token_ids)
    prompt = ""
    encoded = []
    for attempt in range(11):
        prompt = tokenizer.decode(adjusted)
        encoded = list(tokenizer.encode(prompt, add_special_tokens=False))
        if len(encoded) == target or attempt == 10:
            break
        if len(encoded) < target:
            encoded.extend(rng.choice(allowed) for _ in range(target - len(encoded)))
        adjusted = encoded[:target]
    return prompt, len(encoded)


def _synthetic_text(tokenizer, target, prefix, allowed, rng, corpus):
    body_length = target - len(prefix)
    token_ids = [
        *prefix,
        *(
            corpus.take(body_length)
            if corpus is not None
            else [rng.choice(allowed) for _ in range(body_length)]
        ),
    ]
    return _exact_prompt(tokenizer, token_ids, target, allowed, rng)
