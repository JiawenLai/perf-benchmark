# 02 — Prove immutable Hub resource identity

**What to build:** Give remote datasets and tokenizers one reproducible Hub identity contract. Every acquired resource distinguishes the requested revision from immutable revision evidence, verifies content identity on publication and reuse, and fails clearly when the configured Hub Priority Policy cannot establish that evidence.

**Blocked by:** 01 — Deepen safe Runtime Artifact publication.

Status: resolved

- [x] Dataset and tokenizer downloaders return separate requested and resolved revision identities rather than treating a successful request as proof of immutability.
- [x] HuggingFace acquisition records the immutable Hub revision returned by repository metadata and downloads that resolved snapshot.
- [x] ModelScope acquisition records Hub-native immutable revision evidence; a mutable alias such as `master` is never copied into `resolved_revision` without proof.
- [x] If ModelScope cannot establish immutable revision evidence, the resolver records the stage failure and tries the next configured Hub rather than publishing an unverifiable artifact.
- [x] A manifest records Hub, repository, subset/split where applicable, requested revision, immutable resolved revision, content SHA-256, and the applicable acquisition-policy identity.
- [x] Cache reuse compares the full manifest identity and recomputes content SHA-256; a mismatch or corruption is never silently accepted.
- [x] Dataset materialization remains streaming and bounded while calculating content identity; it does not collect the remote dataset in memory.
- [x] Hub order is exactly the configured Hub Priority Policy. No timezone, locale, IP region, model name, or network failure heuristic silently changes that order.
- [x] When all Hubs fail, one error contains a redacted entry for every attempted Hub with repository, requested revision, and failure stage.
- [x] Tests cover both resource types, both Hubs, mutable aliases, immutable revisions, corrupted cache entries, fallback order, and complete failure.
- [x] Resource manifests and user documentation use the same requested-versus-resolved revision terminology from ADR-0004.

## Answer

Implemented and verified through the canonical request lifecycle, frozen bindings, fresh-schema
SQLite, transactional projection, and append-only post-process execution seams. The final acceptance
evidence is summarized in this effort's `map.md`.
