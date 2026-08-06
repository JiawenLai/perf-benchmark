# 01 - Arrow batch Prepared Dataset tracer

**What to build:** A local JSONL OpenAI Messages source travels through bounded Arrow RecordBatch loading, batch normalization, Prepared Dataset publication, Selection, and WorkloadFeed to produce executable requests.

**Blocked by:** None - can start immediately.

**Status:** complete

- [x] The public Prepared Dataset lifecycle accepts a local JSONL source and publishes a usable snapshot.
- [x] Loader and Normalizer exchange bounded Arrow RecordBatch values on the new path.
- [x] Prepared storage remains an internal detail and WorkloadFeed preserves request identity, token facts, and metadata.
- [x] Batch rows, bytes, engine memory, and write queues have hard limits independent of total source size.
- [x] A small lifecycle test proves the complete path without asserting private storage tables.
