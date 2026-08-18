# Require an explicit replay output policy

When a source record has Historical Token Usage but no explicit request-side output limit, `usage.completion_tokens` remains historical evidence and is not silently sent as a future `max_tokens`. A separate Replay Output Policy may explicitly choose source limits, historical completion lengths, or workload overrides as the Requested Output Limit; the Dataset Compatibility Profile never activates that choice. The default therefore preserves observed facts without changing future protocol behavior through an implicit token-cap fallback.
