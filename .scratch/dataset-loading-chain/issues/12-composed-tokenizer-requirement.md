# 12 - Composed Tokenizer Requirement and resolution

**What to build:** Derive Tokenizer Requirement from frozen capabilities and resolve only when exact tokenization is needed, using explicit path, target.model Hub identity, and verified Bundled fallback.

**Blocked by:** 04 - Migrate public profile Normalizers; 05 - Unified Dataset and Tokenizer Resource Locator.

**Status:** complete

- [x] Unused tokenizer paths are not checked, downloaded, or opened.
- [x] Explicit tokenizer locator wins and records local fingerprint.
- [x] Missing locator infers target.model and tries HuggingFace then ModelScope.
- [x] Offline fallback accepts only exact verified Bundled evidence, never similarity.
- [x] Private/self-deployed unmatched IDs produce actionable explicit-local-path errors.
- [x] Provider, commit, fingerprint, evidence, and backend version are recorded.
