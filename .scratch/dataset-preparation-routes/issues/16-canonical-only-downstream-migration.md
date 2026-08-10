# 16 - Canonical-only Downstream Migration

**What to build:** Switch downstream preparation and execution assembly to consume only Prepared Dataset,
Workload Candidate, Prepared Workload, and canonical facts so Orderer, Selector, allocation, feeds, and Trial
preparation no longer know source schemas or Profiles.

**Blocked by:** 08 - Protocol Compatibility Boundary; 15 - Best-effort Cache and Preparation Facts.

**Status:** ready-for-agent

- [ ] Orderer consumes Dataset Source Order or its declared ordering facts without raw rows or worker
      completion order.
- [ ] Selector consumes complete Workload Candidates and Selection Demand without Profile or Normalizer
      imports.
- [ ] Allocation and feed construction reference Prepared Dataset and canonical workload units only.
- [ ] Trial preparation performs static Protocol compatibility checks before target I/O and does not reopen the
      Dataset Source.
- [ ] Runtime request assembly uses canonical request input, User Key, historical facts, and explicit request
      controls without reading raw source JSON.
- [ ] Existing independent and session workload behavior remains stable through the new canonical path.
