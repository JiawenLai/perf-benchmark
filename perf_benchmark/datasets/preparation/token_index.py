"""Immutable columnar token facts for exact Request Selection bounds."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import tempfile
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
import pyarrow as pa
import pyarrow.parquet as pq
from perf_benchmark.core.models import WorkloadView
from perf_benchmark.datasets.preparation import PreparedDatasetRef, PreparedDatasetStore
from perf_benchmark.datasets.preparation.construction import WorkloadConstruction
from perf_benchmark.datasets.preparation.generation import extract_canonical_text

_LOG = logging.getLogger(__name__)
TOKEN_COUNT_CONTRACT_VERSION = "candidate-token-count-v1"
TOKEN_COUNT_SOURCE_POLICY = "historical-prompt-tokens-then-prepared-count-then-current-tokenizer-v1"
FACTS_NAME, METADATA_NAME, _BATCH_ROWS = "facts.parquet", "metadata.json", 512
FACTS_SCHEMA = pa.schema(
    (
        pa.field("candidate_id", pa.string(), nullable=False),
        pa.field("input_tokens", pa.int64(), nullable=False),
        pa.field("origin", pa.string(), nullable=False),
    )
)


class SelectionInputTokenOrigin(str, Enum):
    SOURCE_USAGE = "source_usage"
    CURRENT_TOKENIZER = "current_tokenizer"


@dataclass(frozen=True, slots=True)
class SelectionInputTokenFact:
    candidate_id: str
    input_tokens: int
    origin: SelectionInputTokenOrigin


@dataclass(frozen=True, slots=True)
class CandidateTokenIndexRef:
    location: Path
    identity: str
    candidate_count: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "location", Path(self.location).resolve())

    @property
    def facts_path(self) -> Path:
        return self.location / FACTS_NAME

    def iter_facts(self):
        import duckdb

        with duckdb.connect() as db:
            reader = db.execute(
                "SELECT candidate_id,input_tokens,origin FROM read_parquet(?) ORDER BY candidate_id",
                (str(self.facts_path),),
            ).to_arrow_reader(_BATCH_ROWS)
            for batch in reader:
                for row in batch.to_pylist():
                    yield SelectionInputTokenFact(
                        str(row["candidate_id"]),
                        int(row["input_tokens"]),
                        SelectionInputTokenOrigin(str(row["origin"])),
                    )


class CandidateTokenIndexStore:
    @classmethod
    def build_or_open(
        cls,
        location: str | os.PathLike[str],
        *,
        prepared: PreparedDatasetRef,
        construction: WorkloadConstruction,
        tokenizer: object | None,
        contract_version: str = TOKEN_COUNT_CONTRACT_VERSION,
    ) -> CandidateTokenIndexRef:
        if contract_version != TOKEN_COUNT_CONTRACT_VERSION:
            raise ValueError(f"unsupported Candidate Token Index contract: {contract_version!r}")
        if construction.workload_view is not WorkloadView.REQUEST:
            raise ValueError(
                "input-token Selection bounds support only independent-request candidates"
            )
        missing = candidate_tokenizer_required(prepared, construction)
        tid = str(getattr(tokenizer, "resource_identity", "")) if missing else ""
        tv = str(getattr(tokenizer, "version", "")) if missing else ""
        if missing and tokenizer is None:
            raise ValueError(
                "input-token Selection requires a resolved tokenizer for missing Historical Prompt Tokens"
            )
        if missing and (not tid or not tv):
            raise ValueError(
                "Candidate Token Index requires the resolved tokenizer identity and dependency version"
            )
        identity = cls.identity(
            prepared,
            construction=construction,
            tokenizer_identity=tid,
            tokenizer_version=tv,
            contract_version=contract_version,
        )
        root = Path(location).resolve()
        target = root / identity
        existing = cls._open_if_matching(target, identity)
        if existing is not None:
            _LOG.debug(
                "candidate_token_index_cache_hit identity=%s count=%s",
                identity[:12],
                existing.candidate_count,
            )
            return existing
        _LOG.debug(
            "candidate_token_index_build_begin identity=%s tokenizer=%s",
            identity[:12],
            tid or "none",
        )
        started = time.perf_counter()
        root.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=f".{identity}.", dir=root))
        rows = []
        count = 0
        tokenizer_counts = 0
        writer = None
        try:
            writer = pq.ParquetWriter(staging / FACTS_NAME, FACTS_SCHEMA)
            for record in PreparedDatasetStore.open_records(prepared):
                if record.request_projection_id is None:
                    continue
                if record.historical_usage.prompt_tokens is not None:
                    value = record.historical_usage.prompt_tokens
                    origin = SelectionInputTokenOrigin.SOURCE_USAGE
                elif record.prepared_input_token_count is not None:
                    value = record.prepared_input_token_count
                    origin = SelectionInputTokenOrigin.CURRENT_TOKENIZER
                else:
                    value = tokenizer.count(extract_canonical_text(record))
                    origin = SelectionInputTokenOrigin.CURRENT_TOKENIZER
                    tokenizer_counts += 1
                rows.append(
                    {
                        "candidate_id": record.request_projection_id,
                        "input_tokens": int(value),
                        "origin": origin.value,
                    }
                )
                count += 1
                if len(rows) >= _BATCH_ROWS:
                    writer.write_table(pa.Table.from_pylist(rows, schema=FACTS_SCHEMA))
                    rows.clear()
                    _LOG.debug(
                        "candidate_token_index_progress counted=%s tokenizer_counts=%s elapsed_s=%.1f",
                        count,
                        tokenizer_counts,
                        time.perf_counter() - started,
                    )
            if rows:
                writer.write_table(pa.Table.from_pylist(rows, schema=FACTS_SCHEMA))
            writer.close()
            metadata = {
                "schema_version": "candidate-token-index-v1",
                "identity": identity,
                "prepared_dataset_identity": [
                    prepared.schema_version,
                    prepared.record_format,
                    prepared.artifact_identity,
                ],
                "source_policy": TOKEN_COUNT_SOURCE_POLICY,
                "contract_version": contract_version,
                "tokenizer_identity": tid,
                "tokenizer_version": tv,
                "candidate_count": count,
            }
            (staging / METADATA_NAME).write_text(
                json.dumps(metadata, sort_keys=True, separators=(",", ":")), encoding="utf-8"
            )
            os.replace(staging, target)
            for child in root.iterdir():
                if child != target:
                    shutil.rmtree(child, ignore_errors=True)
        except BaseException:
            if writer is not None:
                writer.close()
            shutil.rmtree(staging, ignore_errors=True)
            raise
        _LOG.debug(
            "candidate_token_index_build_complete count=%s tokenizer_counts=%s elapsed_s=%.1f",
            count,
            tokenizer_counts,
            time.perf_counter() - started,
        )
        return CandidateTokenIndexRef(target, identity, count)

    @staticmethod
    def identity(
        prepared: PreparedDatasetRef,
        *,
        construction: WorkloadConstruction,
        tokenizer_identity: str,
        tokenizer_version: str,
        contract_version: str,
    ) -> str:
        payload = (
            prepared.schema_version,
            prepared.record_format,
            prepared.artifact_identity,
            TOKEN_COUNT_SOURCE_POLICY,
            construction.identity,
            tokenizer_identity,
            tokenizer_version,
            contract_version,
        )
        return hashlib.sha256("\0".join(payload).encode()).hexdigest()

    @staticmethod
    def _open_if_matching(location: Path, expected_identity: str) -> CandidateTokenIndexRef | None:
        if not location.is_dir():
            return None
        try:
            metadata = json.loads((location / METADATA_NAME).read_text(encoding="utf-8"))
            facts = location / FACTS_NAME
            if (
                metadata.get("identity") != expected_identity
                or metadata.get("source_policy") != TOKEN_COUNT_SOURCE_POLICY
                or not facts.is_file()
            ):
                return None
            file = pq.ParquetFile(facts)
            file.close()
            return CandidateTokenIndexRef(
                location, expected_identity, int(metadata["candidate_count"])
            )
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError, pa.ArrowException):
            return None


def candidate_tokenizer_required(
    prepared: PreparedDatasetRef, construction: WorkloadConstruction
) -> bool:
    if construction.workload_view is not WorkloadView.REQUEST:
        raise ValueError("input-token Selection bounds support only independent-request candidates")
    _LOG.debug("candidate_tokenizer_scan_begin")
    started = time.perf_counter()
    required = any(
        r.request_projection_id is not None
        and r.historical_usage.prompt_tokens is None
        and r.prepared_input_token_count is None
        for r in PreparedDatasetStore.open_records(prepared)
    )
    _LOG.debug(
        "candidate_tokenizer_scan_complete required=%s elapsed_s=%.3f",
        required,
        time.perf_counter() - started,
    )
    return required


__all__ = [
    "CandidateTokenIndexRef",
    "CandidateTokenIndexStore",
    "SelectionInputTokenFact",
    "SelectionInputTokenOrigin",
    "TOKEN_COUNT_CONTRACT_VERSION",
    "TOKEN_COUNT_SOURCE_POLICY",
    "candidate_tokenizer_required",
    "FACTS_NAME",
    "METADATA_NAME",
]
