"""Candidate-wide exact token facts built only for token-dependent Selection Policy."""

from __future__ import annotations

import hashlib
import os
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path

from perf_benchmark.datasets.preparation import PreparedDatasetRef, PreparedDatasetStore
from perf_benchmark.datasets.preparation.generation import extract_canonical_text


TOKEN_COUNT_CONTRACT_VERSION = "candidate-token-count-v1"


@dataclass(frozen=True, slots=True)
class CandidateTokenIndexRef:
    location: Path
    identity: str
    candidate_count: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "location", Path(self.location).resolve())

    def token_count(self, candidate_id: str) -> int:
        with sqlite3.connect(self.location) as connection:
            row = connection.execute(
                "SELECT input_tokens FROM candidate_token_facts WHERE candidate_id = ?",
                (candidate_id,),
            ).fetchone()
        if row is None:
            raise KeyError(candidate_id)
        return int(row[0])


class CandidateTokenIndexStore:
    @classmethod
    def build_or_open(
        cls,
        location: str | os.PathLike[str],
        *,
        prepared: PreparedDatasetRef,
        tokenizer: object,
        tokenizer_fingerprint: str,
        contract_version: str = TOKEN_COUNT_CONTRACT_VERSION,
    ) -> CandidateTokenIndexRef:
        if not tokenizer_fingerprint:
            raise ValueError("Candidate Token Index requires a tokenizer fingerprint")
        if contract_version != TOKEN_COUNT_CONTRACT_VERSION:
            raise ValueError(f"unsupported Candidate Token Index contract: {contract_version!r}")
        identity = cls.identity(
            prepared,
            tokenizer_fingerprint=tokenizer_fingerprint,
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
                  tokenizer_fingerprint TEXT NOT NULL,
                  candidate_count INTEGER NOT NULL
                );
                CREATE TABLE candidate_token_facts (
                  candidate_id TEXT PRIMARY KEY,
                  input_tokens INTEGER NOT NULL,
                  turn_count INTEGER NOT NULL
                );
                """
            )
            for candidate in PreparedDatasetStore.open_candidates(prepared):
                token_count = sum(
                    len(
                        tokenizer.encode(
                            extract_canonical_text(record),
                            add_special_tokens=False,
                        )
                    )
                    for record in PreparedDatasetStore.open_candidate_records(
                        prepared, candidate.candidate_id
                    )
                )
                connection.execute(
                    "INSERT INTO candidate_token_facts VALUES (?, ?, ?)",
                    (candidate.candidate_id, token_count, candidate.turn_count),
                )
                count += 1
            connection.execute(
                "INSERT INTO token_index_metadata VALUES (?, ?, ?, ?)",
                (identity, contract_version, tokenizer_fingerprint, count),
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
        tokenizer_fingerprint: str,
        contract_version: str,
    ) -> str:
        construction = PreparedDatasetStore.open_construction(prepared)
        database = prepared.location / PreparedDatasetStore.DATABASE_NAME
        payload = (
            str(database.resolve()),
            prepared.schema_version,
            prepared.record_format,
            construction.identity,
            tokenizer_fingerprint,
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


__all__ = [
    "CandidateTokenIndexRef",
    "CandidateTokenIndexStore",
    "TOKEN_COUNT_CONTRACT_VERSION",
]
