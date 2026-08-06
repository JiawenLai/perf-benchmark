# Dataset Loading Chain implementation map

Status: ready-for-agent
Type: task

## Frontier

- 17 - Contract legacy paths and documentation

## Tickets

1. 01 - Arrow batch Prepared Dataset tracer - complete.
2. 02 - Expand Record Normalizer contract - complete.
3. 03 - Migrate core request Normalizers - complete.
4. 04 - Migrate public profile Normalizers - complete.
5. 05 - Unified Dataset and Tokenizer Resource Locator - complete.
6. 06 - Native official-SDK Dataset loading - complete.
7. 07 - Standard local formats and Selection Scopes - complete.
8. 08 - Bounded hash/load concurrency and mutation detection - complete.
9. 09 - Orderer before Selector - complete.
10. 10 - Canonical multimodal preparation and Media Store - complete.
11. 11 - Protocol media capability and request E2E - complete.
12. 12 - Composed Tokenizer Requirement and resolution - complete.
13. 13 - Source Token Stream and Token Corpus Generation - complete.
14. 14 - Dataset-free and Empirical Generation - complete.
15. 15 - Bounded runtime feed and prefetch - complete.
16. 16 - Supply calibration and Input Starvation invalidation - complete.
17. 17 - Contract legacy paths and documentation - ready; blockers complete.
18. 18 - Final qualification and audit - blocked by 17.

## Execution rule

Implement the frontier in dependency order. Each ticket must be independently demonstrable through the highest existing seam, with tests and diagnostics landing in the same slice. Wide public renames use expand-contract inside the Normalizer migration tickets and contract only after all callers have moved.
