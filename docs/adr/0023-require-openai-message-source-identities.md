# Require OpenAI message source identities

The existing `openai-messages` Profile requires a non-empty top-level `id` and maps it directly to canonical `source_request_id`. It does not derive a replacement from `source_ref` when `id` is missing or invalid; `source_ref` remains the physical source locator used for diagnostics. Preparation must also verify that source request identities are unique within the selected Dataset Selection Scope so one source record cannot silently overwrite or merge with another logical request.
