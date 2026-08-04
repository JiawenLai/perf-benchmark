# 04 — Complete the Tokenizer Runtime Artifact acquisition slice

**What to build:** Make Tokenizer preparation consume a minimal Runtime Artifact acquisition interface and immutable receipt, so revision, cache safety, fallback, publication, and cleanup policy are owned in one deep module.

**Blocked by:** 01 — Establish the canonical errors contract.

**Status:** resolved

- [x] Establish the shared Runtime Artifact acquisition interface and immutable receipt without exposing manifest paths or cache layout.
- [x] Preserve Tokenizer-specific resource adapter behavior for allow-patterns, file-tree validation, tokenizer matching, and fingerprinting.
- [x] Centralize Hub Priority Policy ordering, immutable revision evidence, cache identity, confinement, temporary attempts, manifest validation, atomic publication, cleanup, and structured failure aggregation.
- [x] Preserve Bundled Resource versus Runtime Artifact Cache separation and all existing tokenizer matching/revision semantics.
- [x] Make tokenizer callers consume receipt facts rather than reading manifest files or cache-layout details.
- [x] Add public-seam tests for fallback, cache reuse, integrity failures, symlink/path confinement, publication failures, redaction, and receipt facts.
- [x] Delete the replaced Tokenizer acquisition implementation and private cache-layout tests.

## Answer

Tokenizer preparation now uses the shared Runtime Artifact acquirer and an immutable receipt. The
Tokenizer adapter retains Hub ports, allow-pattern enforcement, file-tree validation, matching, and
fingerprinting; application orchestration no longer reads cache manifests or manages publication.
Fallback, reuse, integrity, confinement, publication, redaction, and receipt tests pass with Ruff,
compileall, and diff checks.
