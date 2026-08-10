# 12 - Independent Empirical-random Model

**What to build:** Add empirical-random generation for independent workloads by learning a bounded typed
Empirical Workload Model from canonical records and sampling new canonical records from it.

**Blocked by:** 09 - Intent, Resolved Route, and Source CLI Migration; 10 - Tokenizer-random Canonical
Generation.

**Status:** ready-for-agent

- [ ] The Route loads and normalizes source data before empirical modeling and never reads raw fields in the
      model builder.
- [ ] The bounded model retains input structure, semantic segment lengths, current-tokenizer features,
      tool-use observations, correlations, and bounded joint archetypes.
- [ ] Historical Prompt Tokens remain independent facts and do not replace current-tokenizer input features.
- [ ] Generative output-limit distributions use only canonical Historical Completion Tokens; missing evidence
      is terminal and no response retokenization or default ratio is used.
- [ ] Embedding and rerank empirical modes do not require completion evidence or output settings.
- [ ] The model is execution-local, bounded, and converges on the shared canonical sink and Workload
      Construction without an independent cache or Plugin Slot.
