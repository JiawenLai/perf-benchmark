---
status: accepted
---

# Use source token usage before tokenizer for selection

An input-token Selection Policy uses a source record's Historical Prompt Tokens when that fact is present,
and invokes the current resolved tokenizer only for records without it. The resulting Selection Input Token
Count records its origin (`source_usage` or `current_tokenizer`) so a mixed candidate population is explicit;
the value is not represented as a uniform current-tokenizer measurement. This avoids repeating expensive
tokenization when the dataset already supplies the needed fact while preserving a deterministic rule for
missing values. If tokenizer computation fails for any record that needs it, Workload Preparation fails as
a terminal preparation error; the record is not silently excluded or converted into a Normalization
Rejection because Selection must see the complete candidate universe.
