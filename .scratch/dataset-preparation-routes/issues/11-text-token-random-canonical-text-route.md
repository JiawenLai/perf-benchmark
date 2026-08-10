# 11 - Text-token-random Canonical Text Route

**What to build:** Add text-token-random generation that normalizes a source first, extracts only ordered
canonical model-input text, and generates deterministic token windows through the shared preparation path.

**Blocked by:** 09 - Intent, Resolved Route, and Source CLI Migration; 10 - Tokenizer-random Canonical
Generation.

**Status:** ready-for-agent

- [ ] The Route requires Dataset Source, Loader, Profile, Record Normalizer, and tokenizer.
- [ ] Canonical text extraction preserves record, message, and Content Part order.
- [ ] Identities, timestamps, User Key, partition keys, usage, Historical Response, tools, structured metadata,
      and media are excluded from the token corpus.
- [ ] The Route fails when no usable canonical text tokens exist.
- [ ] Stable ordinals map to deterministic contiguous token windows, including deterministic exhaustion
      behavior, without inspecting raw source fields.
- [ ] Generated windows converge on canonical Workload Construction and can be consumed by Orderer and
      Selector without a second normalization pass.
