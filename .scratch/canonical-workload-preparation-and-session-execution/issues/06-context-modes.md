# 06 — Execute recorded-snapshot and live-text Context modes

**What to build:** Let operators choose an explicit, auditable Context mode: faithful recorded snapshot replay for arbitrary prepared requests, or live continuation for pure text conversations where successful actual assistant output becomes the next Turn's history.

**Blocked by:** 04 — Publish a unified Prepared Workload and bounded Feed; 05 — Prepare ShareGPT, LooGLE, and SWE Workload Views

**Status:** ready-for-agent

- [ ] Recorded-snapshot mode dispatches every Turn's complete prepared snapshot and never appends an actual response to a later Turn.
- [ ] SWE supports recorded-snapshot only, including Sessions whose tools, tool choice, system messages, and controls differ by Turn.
- [ ] ShareGPT and LooGLE default to recorded-snapshot and may select live-text-continuation only for pure text user/assistant conversations.
- [ ] Live-text-continuation prepares only each new user input and appends successful actual assistant text before the next Turn; recorded answers remain reference facts.
- [ ] Structured tool calls, tool results, dynamic system injection, or non-text content make live mode fail during preparation rather than at runtime.
- [ ] Retry creates a new Attempt without mutating context; successful empty output appends an empty assistant message exactly once.
- [ ] `skip-turn` advances without an assistant entry, while `end-session` and `abort-trial` prevent later Turns according to Session Error Policy.
- [ ] Context mode and Turn shape participate in Prepared Workload identity and Scheduling Facts, with behavior tests for success, retry, skip, and terminal failure.
