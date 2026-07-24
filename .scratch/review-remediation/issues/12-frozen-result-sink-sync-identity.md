# 12 — Require frozen result-sink identity for sync

**What to build:** Every valid remote-sync invocation carries the actual frozen result-sink binding and
non-secret effective configuration from resolution through its local and remote execution facts, with no
placeholder identity reconstructed from an outbox kind.

**Blocked by:** None — can start immediately.

**Status:** resolved

- [x] A sync execution records the resolved sink name, version, frozen configuration, and invocation
  metadata without credentials.
- [x] Missing sink resolution fails explicitly before a misleading placeholder execution can be created,
  while leaving the outbox pending and local SQLite retained.
- [x] A retry after sink resolution succeeds appends a new execution rather than rewriting prior history.
- [x] The execution identity and binding persisted locally match the completed execution delivered to the
  remote sink.
- [x] Public sync service and CLI tests cover missing resolution, delivery failure, retry, and success.
- [x] Focused tests, Ruff, compile checks, and diff checks pass.

## Resolution

Sync now requires a resolved result-sink binding before execution creation. Each execution stores the
actual name/version, redacted binding config, and outbox invocation metadata; detached config reads cannot
mutate its frozen identity. Failed delivery remains pending and retries append new execution IDs.
