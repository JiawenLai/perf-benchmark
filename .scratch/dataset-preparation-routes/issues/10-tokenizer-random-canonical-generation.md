# 10 - Tokenizer-random Canonical Generation

**What to build:** Add source-free tokenizer-random generation that directly emits canonical workload data
for each supported input kind and then uses the shared Workload Construction and publication path.

**Blocked by:** 09 - Intent, Resolved Route, and Source CLI Migration.

**Status:** ready-for-agent

- [ ] `tokenizer-random` requires a tokenizer and forbids a Dataset Source, Loader binding, and Profile
      binding.
- [ ] The generator emits canonical chat, completion, embedding, or rerank ModelInput directly without raw
      source rows, synthetic source descriptors, or an implicit Profile.
- [ ] Input length is recorded as exact Prepared Input Token Count under the resolved tokenizer.
- [ ] Chat and completion `requested_output_tokens` become Requested Output Limit; no Historical Token Usage
      is fabricated.
- [ ] Embedding and rerank reject output-limit distributions and produce no generative output control.
- [ ] Generated records pass the same canonical sink, fixed Workload Construction, and PreparedDatasetRef
      publication path as source data.
