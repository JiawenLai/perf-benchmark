# 01 — Deepen safe Runtime Artifact publication

**What to build:** Make remote tokenizer acquisition safe as one complete configuration-to-cache path. A revision is opaque Hub identity rather than a filesystem path, publication is atomic and confined to the Runtime Artifact Cache, and failed acquisition cannot delete unrelated cache entries or user data.

**Blocked by:** None — can start immediately.

Status: resolved

- [x] A raw revision is never used as an absolute or relative destination path; a deterministic encoded identity supports legitimate refs containing `/` without path traversal.
- [x] Every replace, rename, and recursive cleanup target is proven to be a descendant of the configured Runtime Artifact Cache before mutation.
- [x] Attempt-owned temporary directories are the only unconditional cleanup targets, including downloader, fingerprint, manifest, and publication failures.
- [x] Publication remains atomic: readers observe either the previous verified artifact or the complete new artifact, never a partially downloaded directory.
- [x] Cache reuse verifies the tokenizer repository, requested revision, acquisition policy version, selected file policy, and `trust_remote_code` before returning an artifact.
- [x] Changing `trust_remote_code` or the acquisition/file policy cannot reuse an incompatible cached tokenizer.
- [x] Tests cover absolute revisions, parent traversal, nested refs, long values, control-character edge cases, and replacement failures while preserving sentinel files outside and beside the cache entry.
- [x] The public resource-preparation seam is exercised with a fake downloader and temporary cache; tests do not depend only on private helper calls.
- [x] Errors identify the acquisition stage without exposing credentials, tokenizer file contents, or unrelated filesystem paths.
- [x] Relevant tokenizer configuration and Runtime Artifact Cache documentation describe the opaque revision namespace and confinement guarantee.

## Answer

Implemented and verified through the canonical request lifecycle, frozen bindings, fresh-schema
SQLite, transactional projection, and append-only post-process execution seams. The final acceptance
evidence is summarized in this effort's `map.md`.
