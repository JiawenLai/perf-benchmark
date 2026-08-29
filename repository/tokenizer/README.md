# Bundled tokenizer repository

This directory contains tokenizer-only snapshots downloaded from ModelScope. Model weight
files are intentionally excluded. Each family is stored once when multiple parameter sizes
have identical tokenizer files.

The runtime matches a normalized service model ID against `index.json`. Verified matches are
safe for automatic use. Unverified fallback entries require warning mode; strict mode rejects
them.

Included families:

- DeepSeek V3, V3.1, V3.2;
- `deepseek-ai/DeepSeek-V4-Pro` and `deepseek-ai/DeepSeek-V4-Flash` (both map to
  `deepseek-v4`; their tokenizer files have identical hashes);
- GLM 5.1 and 5.2 (identical tokenizer vocabulary; the cached config uses 5.2 limits);
- Qwen 3.5 parameter variants (identical tokenizer/vocabulary/merges hashes).

Only standard `tokenizer.json` snapshots are included. Repositories that require custom Python,
Transformers, or Tiktoken runtime code are not bundled.

Qwen 3.6 did not have a ModelScope tokenizer snapshot at cache generation time. It is recorded
as an unverified Qwen 3.5 fallback and is rejected by the default strict policy.

Original license and third-party notice files are retained in each tokenizer directory.
