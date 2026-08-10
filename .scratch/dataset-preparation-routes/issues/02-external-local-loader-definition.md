# 02 - External Local Loader Definition

**What to build:** Make one repository-external physical Loader discoverable and usable for a local JSON
and JSONL source through the typed Loader Definition contract, while keeping the legacy preparation path as
the compatibility consumer during migration.

**Blocked by:** 01 - Canonical Facts and PreparedDatasetRef Expand.

**Status:** ready-for-agent

- [ ] A Loader Definition is discovered through the fixed Loader entry-point group without a host kind
      literal.
- [ ] Loader identity, version, strict settings, physical capabilities, and applicability facts are typed.
- [ ] The local Loader emits bounded Arrow batches in deterministic Dataset Source Order and preserves raw
      physical values for the Profile seam only.
- [ ] Recognized read, schema, or integrity failures are terminal; only an unavailable source advances an
      automatic resolution stage.
- [ ] The Loader cannot create canonical workload records, invoke a Profile, or encode a Protocol request.
- [ ] External-distribution and Loader conformance tests run without importing private registry storage.
