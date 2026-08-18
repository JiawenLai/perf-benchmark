---
status: accepted
---

# Use Recorded Snapshot Replay for SWE

The SWE Dataset Profile maps `token_name` to explicit Session membership, `created` to deterministic Turn order,
and each source file to one complete Turn Request Snapshot. A snapshot owns its `messages`, `tools`, `tool_choice`,
and request controls; these values are not Session-global and may change between Turns. Load Execution dispatches
each snapshot in order and persists the actual response as a result fact, but never appends that response to a
later snapshot. This replays the recorded Agent trace, including recorded assistant/tool/system messages, without
pretending to execute live tools or dynamically continue an Agent. The selected Protocol must still validate and
encode every snapshot before the Trial starts.
