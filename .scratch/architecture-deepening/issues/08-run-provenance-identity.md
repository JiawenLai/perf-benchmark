# 08 — Deepen Run Provenance construction and canonical identity

**What to build:** Make one Run Provenance module own complete manifest construction and canonical resume identity, so Run begin and resume use one authoritative reproducibility rule.

**Blocked by:** 07 — Deepen Prepared Dataset lifecycle for the Run path.

**Status:** resolved

- [x] Establish the Run Provenance interface for complete facts, canonical identity projection, redacted persistence representation, and resume comparison.
- [x] Migrate application Run manifest construction into Run Provenance without changing existing persisted facts.
- [x] Preserve all load-bearing identity inputs: execution configuration, Prepared Dataset/snapshot, dataset identity, selection identity, module/adapter graph, trial plugins, scheduling/projection/formula contracts, and tool version.
- [x] Make display-only manifest changes independent from canonical resume identity where current behavior treats them as non-load-bearing.
- [x] Preserve explicit rejection of incompatible resume and prevent overwrite of incompatible existing facts.
- [x] Keep SQLite connection, transactions, statuses, and event ingestion in the persistence module.
- [x] Add characterization and behavior tests for complete manifests, identity stability, resume acceptance, mismatch errors, and redaction.

## Answer

Run Provenance now owns complete manifest construction, frozen facts, plain persistence projection, and
canonical identity hashing/comparison. Application assembly supplies typed provenance inputs; SQLite
continues to own transactions and statuses. Identity covers execution config, prepared snapshot and
dataset, selection, component/trial graph, contracts, formulas, and tool version while ignoring
volatile display facts. Characterization, resume, health, and application tests pass.
