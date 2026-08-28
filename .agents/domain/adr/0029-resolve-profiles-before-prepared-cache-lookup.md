---
status: superseded
superseded_by: ADR-0060
---
# Resolve Profiles before Prepared Dataset cache lookup

Automatic Profile Detection runs against the currently installed Profile catalog before any Prepared Dataset cache lookup, so a newly installed conflicting Profile cannot be bypassed by an older cached result. Detection still requires exactly one conclusive match and freezes that concrete Profile for the current preparation. Candidate results and evidence remain independent preparation diagnostics; they are not folded into a semantic cache identity or used to prove that the current Plugin environment matches an earlier run.
