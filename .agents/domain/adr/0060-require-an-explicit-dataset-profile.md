---
status: accepted
---

# Require an explicit Dataset Compatibility Profile

Every source-backed Dataset Preparation Route requires an explicit Dataset Compatibility Profile binding.
The selected Profile performs full strict normalization and any incompatibility is terminal; the system does
not sample the source to detect Profiles, score or rank possible matches, treat one inconclusive probe as a
match, or retry another Profile after failure. Profile Plugins and their strict settings remain extensible,
while Dataset Probe and automatic Profile Detection are removed. This supersedes ADR-0011 through ADR-0015,
ADR-0029, and ADR-0030. Automatic-resolution leftovers in ADR-0006, ADR-0012, ADR-0016, and ADR-0018
are likewise superseded for omit-profile / auto-detect clauses.
