# 10 - Canonical multimodal preparation and Media Store

**What to build:** Preserve ordered Text and Media Reference content from native/local datasets through Normalizer and Prepared Dataset, localizing media into an atomic lifecycle-owned Media Store.

**Blocked by:** 04 - Migrate public profile Normalizers; 06 - Native official-SDK Dataset loading; 07 - Standard local formats and Selection Scopes.

**Status:** complete

- [x] Chat content parts retain order, mixed text/media composition, and source identity.
- [x] Local media is validated and remote media is localized during preparation, never during target I/O.
- [x] Media artifacts share publication, lease, cache reuse, and cleanup semantics with the Prepared Dataset.
- [x] Dataset safety limits cover item size, decoded structure, aggregate bytes, cardinality, and combinations.
- [x] Unsupported, missing, corrupt, or over-limit media fails preparation without implicit transcoding.
