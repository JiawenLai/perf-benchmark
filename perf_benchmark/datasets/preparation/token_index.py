from __future__ import annotations
# ruff: noqa: E701,E702

import hashlib
import json
import os
import shutil
import tempfile
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
import pyarrow as pa
import pyarrow.parquet as pq
from perf_benchmark.core.models import WorkloadView
from perf_benchmark.datasets.preparation import PreparedDatasetRef, PreparedDatasetStore
from perf_benchmark.datasets.preparation.construction import WorkloadConstruction
from perf_benchmark.datasets.preparation.generation import extract_canonical_text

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

    def __post_init__(self):
        object.__setattr__(self, "location", Path(self.location).resolve())

    @property
    def facts_path(self):
        return self.location / FACTS_NAME

    def _query(self, sql, candidate_id):
        import duckdb

        with duckdb.connect() as db:
            return db.execute(sql, (str(self.facts_path), candidate_id)).fetchone()

    def token_count(self, candidate_id):
        row = self._query(
            "SELECT input_tokens FROM read_parquet(?) WHERE candidate_id = ?", candidate_id
        )
        if row is None:
            raise KeyError(candidate_id)
        return int(row[0])

    def token_fact(self, candidate_id):
        row = self._query(
            "SELECT input_tokens, origin FROM read_parquet(?) WHERE candidate_id = ?", candidate_id
        )
        if row is None:
            raise KeyError(candidate_id)
        return SelectionInputTokenFact(
            candidate_id, int(row[0]), SelectionInputTokenOrigin(str(row[1]))
        )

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
        location,
        *,
        prepared: PreparedDatasetRef,
        construction: WorkloadConstruction,
        tokenizer,
        contract_version=TOKEN_COUNT_CONTRACT_VERSION,
    ):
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
        target = Path(location).resolve()
        existing = cls._open_if_matching(target, identity)
        if existing:
            return existing
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.", dir=target.parent))
        rows = []
        count = 0
        writer = pq.ParquetWriter(staging / FACTS_NAME, FACTS_SCHEMA)
        try:
            for record in PreparedDatasetStore.open_records(prepared):
                value, origin = (
                    (record.historical_usage.prompt_tokens, SelectionInputTokenOrigin.SOURCE_USAGE)
                    if record.historical_usage.prompt_tokens is not None
                    else (
                        (
                            record.prepared_input_token_count,
                            SelectionInputTokenOrigin.CURRENT_TOKENIZER,
                        )
                        if record.prepared_input_token_count is not None
                        else (
                            tokenizer.count(extract_canonical_text(record)),
                            SelectionInputTokenOrigin.CURRENT_TOKENIZER,
                        )
                    )
                )
                rows.append(
                    {
                        "candidate_id": record.source_request_id,
                        "input_tokens": int(value),
                        "origin": origin.value,
                    }
                )
                count += 1
                if len(rows) >= _BATCH_ROWS:
                    writer.write_table(pa.Table.from_pylist(rows, schema=FACTS_SCHEMA))
                    rows.clear()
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
            shutil.rmtree(target, ignore_errors=True)
            os.replace(staging, target)
        except BaseException:
            writer.close()
            shutil.rmtree(staging, ignore_errors=True)
            raise
        return CandidateTokenIndexRef(target, identity, count)

    @staticmethod
    def identity(
        prepared, *, construction, tokenizer_identity, tokenizer_version, contract_version
    ):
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
    def _open_if_matching(location, expected_identity):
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
    return any(
        r.historical_usage.prompt_tokens is None and r.prepared_input_token_count is None
        for r in PreparedDatasetStore.open_records(prepared)
    )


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
