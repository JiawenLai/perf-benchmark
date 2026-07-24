# 04 — Durable remote-sync executions

**What to build:** Remote sync uses the frozen result-sink binding and durably stores an append-only Post-process Execution in MySQL before a remote-only run may remove its local SQLite database.

**Blocked by:** 01 — Canonical fresh result schema; 03 — Terminal export executions.

**Status:** resolved

- [x] Each sync and retry appends a distinct execution using the actual sink name, version, and non-secret effective configuration.
- [x] MySQL stores canonical Run, Trial, and append-only Post-process Execution facts associated with the canonical Run ID.
- [x] Successful remote-only delivery removes local SQLite only after the remote terminal execution is durable.
- [x] Any projection or remote execution persistence failure leaves the outbox pending and retains local SQLite.
- [x] A real isolated Docker MySQL verification proves remote-only durability without logging credentials or benchmark contents.
- [x] Focused sync tests, Ruff, and compile checks pass.

## Resolution

Remote sync now carries one typed execution ID and the actual frozen result-sink binding through local
SQLite and the MySQL transaction. MySQL durably stores Run, Trial, and append-only execution facts
before local outbox completion can permit remote-only deletion. Failed retries remain pending and append
new local executions. The focused sync suite passed (9 tests; the opt-in integration test skipped by
default), and the explicit isolated Docker MySQL gate passed once with matching local/remote execution
IDs and no password in persisted config. Ruff and compileall pass.
