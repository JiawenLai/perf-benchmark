# Shared prefix ratio implementation plan

User-approved scope: retain `shared_prefix_tokens`, add `shared_prefix_ratio`, and reject simultaneous configuration. Reuse the existing offline fixed-length tokenid generator and its exact-ID/text delivery modes.

- Accept a finite numeric ratio in [0, 1] or a percentage string in [0%, 100%].
- Compute the shared sampled-ID count by flooring input length times the decimal ratio, without cold-start compensation. Preserve the existing explicit-token behavior.
- Reject combinations of ratio, explicit tokens and the existing target hit rate, including zero-valued controls. Reuse existing block-size validation after resolution; do not silently change the requested ratio to align blocks.
- Record the requested normalized ratio and the resolved integer token count in the manifest. Existing recipes and their cached artifacts retain their behavior.
- Keep generation deterministic: a ratio recipe and its equivalent explicit-token recipe must produce the same payloads with the same seed.
- Keep this change in corpus generation, examples, documentation and tests. The separate Run-entry generation workflow and the optional-isolation warmup issue are outside this parameter change.

## Verification

- [x] Observe new behavior tests fail before implementation (41 failures from unsupported ratio configuration).
- [x] Implement parsing, exclusivity, resolved metadata and examples (41 new behavior cases passed).
- [x] Verify exact token-ID and decoded-text generation, offline cache entry, and generated-prefix warmup through mock (320 passed, 34 skipped; lock, Ruff and diff checks passed).
- [x] Run one full default Python regression: 4234 passed, 63 skipped, 2 deselected in 819.22 seconds. No warnings. Retain the earlier C1000 integrity failures; this run validates the new corpus change and does not establish their cause.

The earlier PR #158 remains a draft while its recorded C1000 integrity failure is unresolved. Do not represent this parameter change as fixing that failure.
