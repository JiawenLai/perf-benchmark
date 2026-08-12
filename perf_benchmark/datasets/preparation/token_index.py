"""Candidate-wide exact token facts built only for token-dependent Selection Policy."""

from __future__ import annotations

import hashlib
import os
import sqlite3
import tempfile
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from perf_benchmark.datasets.preparation import PreparedDatasetRef, PreparedDatasetStore
from perf_benchmark.core.models import WorkloadView
from perf_benchmark.datasets.preparation.construction import WorkloadConstruction
from perf_benchmark.datasets.preparation.generation import extract_canonical_text


TOKEN_COUNT_CONTRACT_VERSION = "candidate-token-count-v1"
TOKEN_COUNT_SOURCE_POLICY = "historical-prompt-tokens-then-current-tokenizer-v1"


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

    def token_count(self, candidate_id: str) -> int:
        return self.token_fact(candidate_id).input_tokens

    def token_fact(self, candidate_id: str) -> SelectionInputTokenFact:
        with sqlite3.connect(self.location) as connection:
            row = connection.execute(
                "SELECT input_tokens, origin FROM candidate_token_facts WHERE candidate_id = ?",
                (candidate_id,),
            ).fetchone()
        if row is None:
            raise KeyError(candidate_id)
        return SelectionInputTokenFact(
            candidate_id, int(row[0]), SelectionInputTokenOrigin(row[1])
        )

    def iter_facts(self):
        with sqlite3.connect(self.location) as connection:
            rows = connection.execute(
                "SELECT candidate_id, input_tokens, origin "
                "FROM candidate_token_facts ORDER BY candidate_id"
            )
            for candidate_id, input_tokens, origin in rows:
                yield SelectionInputTokenFact(
                    str(candidate_id),
                    int(input_tokens),
                    SelectionInputTokenOrigin(origin),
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
        requires_tokenizer = candidate_tokenizer_required(prepared, construction)
        tokenizer_identity = (
            str(getattr(tokenizer, "resource_identity", "")) if requires_tokenizer else ""
        )
        tokenizer_version = (
            str(getattr(tokenizer, "version", "")) if requires_tokenizer else ""
        )
        if requires_tokenizer and tokenizer is None:
            raise ValueError(
                "input-token Selection requires a resolved tokenizer for missing "
                "Historical Prompt Tokens"
            )
        if requires_tokenizer and not tokenizer_identity:
            raise ValueError(
                "Candidate Token Index requires the resolved tokenizer identity"
            )
        if requires_tokenizer and not tokenizer_version:
            raise ValueError(
                "Candidate Token Index requires the tokenizer dependency version"
            )
        identity = cls.identity(
            prepared,
            construction=construction,
            tokenizer_identity=tokenizer_identity,
            tokenizer_version=tokenizer_version,
            contract_version=contract_version,
        )
        target = Path(location).resolve()
        existing = cls._open_if_matching(target, identity)
        if existing is not None:
            return existing
        target.parent.mkdir(parents=True, exist_ok=True)
        descriptor, staging_name = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".sqlite3", dir=target.parent
        )
        os.close(descriptor)
        staging = Path(staging_name)
        connection = sqlite3.connect(staging)
        count = 0
        try:
            connection.executescript(
                """
                CREATE TABLE token_index_metadata (
                  identity TEXT NOT NULL,
                  contract_version TEXT NOT NULL,
                  source_policy TEXT NOT NULL,
                  tokenizer_identity TEXT NOT NULL,
                  tokenizer_version TEXT NOT NULL,
                  candidate_count INTEGER NOT NULL
                );
                CREATE TABLE candidate_token_facts (
                  candidate_id TEXT PRIMARY KEY,
                  input_tokens INTEGER NOT NULL,
                  origin TEXT NOT NULL
                );
                """
            )
            for record in PreparedDatasetStore.open_records(prepared):
                if record.historical_usage.prompt_tokens is not None:
                    token_count = record.historical_usage.prompt_tokens
                    origin = SelectionInputTokenOrigin.SOURCE_USAGE
                elif record.prepared_input_token_count is not None:
                    token_count = record.prepared_input_token_count
                    origin = SelectionInputTokenOrigin.CURRENT_TOKENIZER
                else:
                    assert tokenizer is not None
                    token_count = tokenizer.count(extract_canonical_text(record))
                    origin = SelectionInputTokenOrigin.CURRENT_TOKENIZER
                connection.execute(
                    "INSERT INTO candidate_token_facts VALUES (?, ?, ?)",
                    (record.source_request_id, token_count, origin.value),
                )
                count += 1
            connection.execute(
                "INSERT INTO token_index_metadata VALUES (?, ?, ?, ?, ?, ?)",
                (
                    identity,
                    contract_version,
                    TOKEN_COUNT_SOURCE_POLICY,
                    tokenizer_identity,
                    tokenizer_version,
                    count,
                ),
            )
            connection.commit()
            connection.close()
            os.replace(staging, target)
        except BaseException:
            connection.close()
            staging.unlink(missing_ok=True)
            raise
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
    def _open_if_matching(
        location: Path, expected_identity: str
    ) -> CandidateTokenIndexRef | None:
        if not location.is_file():
            return None
        try:
            with sqlite3.connect(location) as connection:
                row = connection.execute(
                    "SELECT identity, candidate_count FROM token_index_metadata"
                ).fetchone()
        except sqlite3.Error:
            return None
        if row is None or row[0] != expected_identity:
            return None
        return CandidateTokenIndexRef(location, str(row[0]), int(row[1]))


def candidate_tokenizer_required(
    prepared: PreparedDatasetRef, construction: WorkloadConstruction
) -> bool:
    if construction.workload_view is not WorkloadView.REQUEST:
        raise ValueError(
            "input-token Selection bounds support only independent-request candidates"
        )
    return any(
        record.historical_usage.prompt_tokens is None
        and record.prepared_input_token_count is None
        for record in PreparedDatasetStore.open_records(prepared)
    )


__all__ = [
    "CandidateTokenIndexRef",
    "CandidateTokenIndexStore",
    "SelectionInputTokenFact",
    "SelectionInputTokenOrigin",
    "TOKEN_COUNT_CONTRACT_VERSION",
    "TOKEN_COUNT_SOURCE_POLICY",
    "candidate_tokenizer_required",
]
