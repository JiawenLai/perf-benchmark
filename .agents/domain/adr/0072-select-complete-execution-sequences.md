---
status: accepted
---

# Select complete Execution Sequences

Selection operates on complete Execution Sequence candidates. Request View evaluates one Request Projection
candidate. Session View evaluates the entire ordered Session and all required Turns together; a failed Turn
predicate, missing required media, or incompatible request capability rejects the complete Session candidate.
Before Trial Allocation, the selected Protocol validates every Turn's message roles, structured tool calls, tool
results and identifiers, tools, tool choice, content kinds, media, and request controls. Any unsupported required
Turn excludes the whole Sequence and records its Sequence identity, Turn ordinal, capability code, and resulting
population counts in the Preparation Count Ledger. Selection never removes an interior Turn, renumbers remaining
Turns, or synthesizes a shorter Session.
