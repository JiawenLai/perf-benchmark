# 15 - Bounded runtime feed and prefetch

**What to build:** Keep Dataset, media, and dynamic-turn production outside the target event loop and supply the existing WorkloadFeed through a bounded row-and-byte prefetch queue.

**Blocked by:** 08 - Bounded hash/load concurrency and mutation detection; 09 - Orderer before Selector; 11 - Protocol media capability and request E2E; 13 - Source Token Stream and Token Corpus Generation; 14 - Dataset-free and Empirical Generation.

**Status:** complete

- [x] Target network event-loop code performs no Dataset, media, tokenizer, or dynamic-turn file I/O.
- [x] Prefetch is bounded simultaneously by units and serialized bytes.
- [x] Producer maintains a configured internal water level without unbounded memory growth.
- [x] Text, media, conversation, and generated workloads share the existing feed seam.
- [x] Feed diagnostics expose queue occupancy, producer/consumer rates, waits, and memory high-water.
