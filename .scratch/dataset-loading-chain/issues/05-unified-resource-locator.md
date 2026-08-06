# 05 - Unified Dataset and Tokenizer Resource Locator

**What to build:** Resolve Dataset and Tokenizer locators using one fixed chain: explicit local path first, then HuggingFace, then ModelScope, with structured attempts and actionable local fallback errors.

**Blocked by:** 02 - Expand Record Normalizer contract.

**Status:** complete

- [x] Existing absolute and relative local paths win over same-shaped Hub IDs.
- [x] Missing explicit local paths fail locally and are never silently interpreted as Hub IDs.
- [x] `namespace/name` uses HuggingFace then ModelScope without provider or priority configuration.
- [x] Offline local resources work without either provider installed or reachable.
- [x] Resolved revision, provider attempts, artifact identity, and failure guidance are available as provenance.
- [x] Tokenizer resolution can report that an explicit local locator is required for private/self-deployed IDs.
