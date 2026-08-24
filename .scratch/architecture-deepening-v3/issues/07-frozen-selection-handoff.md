# 07 — Frozen Selection handoff

**What to build:** Make the Selection-to-Prepared-Workload handoff explicit. Selection owns eligibility, ordering, quota, randomness, rank allocation, identity hashes, and provenance; the resulting Selection is frozen before any payload materialization begins.

**Blocked by:** None — can start immediately.

**Status:** resolved

- [ ] Selection remains the immutable ordered result of one Selection Policy and Selection Demand.
- [ ] Eligibility, ordering, quota, randomness, rank allocation, and provenance are resolved before materialization.
- [ ] Selection identity, selected count, selected-ID hashes, rank allocation, and order are deterministic and auditable.
- [ ] Prepared Workload materialization receives the frozen Selection as its only selection input.
- [ ] Materialization cannot reselect, reorder, change rank allocation, or alter selected count.
- [ ] Selection tests do not require tokenizer, media, protocol, or artifact materialization.

## Answer

Selection returns a frozen ordered `SelectionPoolRef`; materialization consumes that rank stream and
cannot reselect or reorder it. Public tests assert unchanged Selection identity, count, order, rank
hash, selected-ID hash, and provenance across the handoff.
- [ ] ADR-0052, ADR-0064, and ADR-0068 semantics remain unchanged.
