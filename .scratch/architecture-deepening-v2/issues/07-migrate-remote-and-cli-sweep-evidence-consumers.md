# 07 - Migrate Remote and CLI Sweep Evidence Consumers

**What to build:** Make remote Run projection and CLI qualification/exit decisions consume the same
canonical `Sweep Point Evidence` facts used by local reports, with bounded iteration.

**Blocked by:** 05 - Build Canonical Sweep Point Evidence Reader.

Status: resolved

- [x] Remote payloads use typed evidence and preserve persisted availability/count fields.
- [x] CLI exit status reads canonical point and metric qualification without direct repetition SQL.
- [x] Resume and fresh execution produce the same persisted qualification decision.
- [x] Remote and CLI consumers do not fallback to unknown formula versions.
- [x] Remote/CLI tests cover asymmetric metric availability and bounded evidence reads.

## Answer

Remote projection validates canonical evidence and lets SQLite assemble the outbox JSON. CLI exit
status treats persisted Sweep Point qualification as authoritative over individual repetitions.
