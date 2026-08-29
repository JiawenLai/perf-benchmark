---
status: accepted
---

# Use tokenizer.json as the only Tokenizer Runtime

The benchmark needs token counting, deterministic encode/decode, vocabulary size, and special-token identities;
it does not need model configuration, generation helpers, or arbitrary tokenizer Python classes. The fixed
Tokenizer Runtime therefore uses only `tokenizers.Tokenizer` and accepts one standard `tokenizer.json`, supplied
as a local file, found under a local or bundled directory, or acquired through the existing Hugging Face /
ModelScope Runtime Artifact flow. Remote acquisition downloads an allowlisted tokenizer snapshot, requires
`tokenizer.json` before publication, records the resolved revision, and never downloads or executes remote code.

Transformers and Tiktoken dependencies, custom-code flags, adapters, bundled snapshots, and compatibility paths
are removed. A model repository that publishes only custom Python or `tiktoken.model` is unsupported until the
operator or upstream repository supplies a standard `tokenizer.json`. This keeps one loading path for counting
and generated Corpus preparation and avoids a general Tokenizer Adapter layer while only one runtime exists.

This supersedes ADR-0046.
