# 09 - Orderer before Selector

**What to build:** Assign the complete Prepared Dataset order before applying any Selector, so preserve, historical, random, first-N, and quota behavior are deterministic under parallel loading.

**Blocked by:** 01 - Arrow batch Prepared Dataset tracer; 08 - Bounded hash/load concurrency and mutation detection.

**Status:** complete

- [x] Frozen bindings contain one Orderer followed by the Selector chain.
- [x] Default rank uses stable source key and ignores physical insertion or worker completion order.
- [x] Explicit Compatibility Profile timestamp parsing is the only filename-time ordering path.
- [x] Selectors filter, quota, or truncate without changing surviving rank or adding hidden ordering.
- [x] Historical and random selection semantics are expressed as Orderer plus ordinary Selector.
- [x] Repeated runs produce identical selected IDs, ranks, and manifest hashes.
