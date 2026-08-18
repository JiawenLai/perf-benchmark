---
status: accepted
---

# Separate recorded and live text Context modes

Conversation-shaped Profiles may prepare two explicit Context modes. `recorded-snapshot` is the default for
ShareGPT and LooGLE: each Turn carries its complete recorded prefix and the actual response does not change later
requests. `live-text-continuation` prepares only the new user input per Turn and appends the successful actual
assistant text before the next Turn; recorded assistant answers remain reference facts rather than runtime
context. Live mode accepts only pure text user/assistant conversations and fails preparation when structured tool
calls, tool results, or dynamic system injections would require a live Agent executor. The Context mode and Turn
shape participate in Prepared Workload identity and Scheduling Facts. SWE supports only `recorded-snapshot`.
In live mode, retry does not mutate context and only a successful terminal Turn appends an assistant message; a
successful empty output appends an empty assistant message. `skip-turn` advances without an assistant entry and
never substitutes the recorded answer, while `end-session` and `abort-trial` prevent later Turns according to the
existing Session Error Policy.
