---
status: accepted
---

# Persist preparation population counts

Preparation must make every workload-population change observable. The Profile records source rows, accepted
canonical records, and rejected source items with reason codes. Workload Views record Request Projection count
and Session Population count independently. Selection records eligible and selected candidate counts plus the
policy reason for any reduction; Trial Allocation records each Trial's frozen Trial Session Supply and phase
reservations. These facts form one Preparation Count Ledger, are persisted in preparation diagnostics, and are
also summarized in the preparation log with actual counts. Load Execution never silently filters, expands, or
reinterprets these populations, and a warning without the corresponding counts is invalid. Request View uses
only its Request Projection counts for Selection, Allocation, and dispatch; any Session Population derived from
the same source remains lineage statistics and has no Request scheduling authority.
