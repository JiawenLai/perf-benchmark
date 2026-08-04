# architecture-deepening map

Status: ready-for-agent
Triage: ready-for-agent

The approved breakdown uses ten minimal tracer-bullet tickets. Each ticket closes one observable seam and deletes the implementation it replaces.

| Ticket | Status | Dependency |
|---|---|---|
| [01 — Canonical errors contract](issues/01-canonical-errors-contract.md) | resolved | none |
| [02 — Chat/Completions SSE framing](issues/02-chat-completions-sse-framing.md) | resolved | 01 |
| [03 — Responses SSE framing](issues/03-responses-sse-framing.md) | resolved | 02 |
| [04 — Tokenizer Runtime Artifact acquisition](issues/04-tokenizer-runtime-artifact-acquisition.md) | resolved | 01 |
| [05 — Dataset Runtime Artifact acquisition](issues/05-dataset-runtime-artifact-acquisition.md) | resolved | 04 |
| [06 — Offline Prepared Dataset lifecycle](issues/06-offline-prepared-dataset-lifecycle.md) | resolved | 04, 05 |
| [07 — Run Prepared Dataset lifecycle](issues/07-run-prepared-dataset-lifecycle.md) | resolved | 06 |
| [08 — Run Provenance identity](issues/08-run-provenance-identity.md) | resolved | 07 |
| [09 — Run Provenance fact append](issues/09-run-provenance-fact-append.md) | resolved | 08 |
| [10 — Architecture deepening verification](issues/10-architecture-deepening-verification.md) | claimed | 02, 03, 05, 07, 09 |

## Shared completion gates

- Behavior-equivalent external contracts remain unchanged.
- New tests cross the highest agreed seam and avoid private implementation details.
- Replaced implementation and temporary compatibility facades are deleted.
- Typed errors preserve stable code/stage/fallback semantics and redact sensitive context.
- Streaming, read-only, bounded-memory, reproducibility, persistence, and import-boundary constraints remain satisfied.
- Focused tests, Ruff, compileall, diff check, architecture tests, and the complete non-E2E suite pass.
