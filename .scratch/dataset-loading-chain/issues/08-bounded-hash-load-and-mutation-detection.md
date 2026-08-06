# 08 - Bounded hash/load concurrency and mutation detection

**What to build:** Make large multi-file Selection Scopes use internally derived bounded concurrency for identity and loading, while atomically rejecting source mutations.

**Blocked by:** 07 - Standard local formats and Selection Scopes.

**Status:** complete

- [x] Hash and loading use bounded task windows rather than one future per file.
- [x] Effective concurrency is derived from CPU, bytes, memory, and file descriptors without a user worker setting.
- [x] A single ordinary JSON file remains sequential; columnar engines may parallelize row groups internally.
- [x] Every record carries a stable source key independent of worker completion order.
- [x] File hashes aggregate deterministically by relative path and cache miss performs only hash and load content passes.
- [x] Added, removed, or modified selected files delete temporary output and report a structured dataset-changed error.
- [x] Diagnostics record effective concurrency, file count, throughput, queue/batch high-water, and RSS high-water.
