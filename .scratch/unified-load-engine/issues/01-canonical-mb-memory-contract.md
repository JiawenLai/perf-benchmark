# 01 — Establish the canonical MB memory contract

**What to build:** Allow benchmark operators to configure, inspect, and diagnose every scheduler
memory bound in MB while preserving exact integer-byte enforcement internally. Introduce the MB form
beside the legacy byte form so the repository remains green during migration.

**Blocked by:** None — can start immediately.

Status: resolved

- [x] Strict configuration accepts canonical MB fields for dataset prefetch and Session context bounds.
- [x] `1 MB` is consistently defined as `1024 × 1024 bytes`, with one composition-time conversion to integer bytes.
- [x] Conflicting MB and legacy byte values fail before preparation or Trial execution.
- [x] CLI, TOML schema, examples, diagnostics, manifests, and user-facing errors use MB terminology and values.
- [x] Legacy byte fields remain temporarily accepted only as an undocumented migration form and produce the same internal bound.
- [x] A prepared unit or dynamic context above its configured bound fails explicitly without truncation, skipping, or a first-item exception.
- [x] Focused configuration, cursor, context-bound, schema, and application tests pass.

## Answer

Implemented through the single Trial-oriented `LoadEngine`, frozen scheduling policy, typed
commands, bounded runtime state, and canonical event/fact lifecycle. The five workload modes have
focused scheduling and engine coverage; no parallel production scheduler remains.
