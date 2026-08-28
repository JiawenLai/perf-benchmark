---
status: accepted
---

# Require explicit Session membership

Canonical Request Records may carry explicit `session_key` and `turn_ordinal` facts produced by the Dataset
Profile. Session View requires those facts and groups only by that declared membership; it never reconstructs
Sessions from a User Key, timestamps, record adjacency, or an idle-gap heuristic. Request View may flatten the
same records into independent Requests. This keeps source-format interpretation in Profile Plugins, keeps
Workload View independent from Trial scheduling, and makes an incomplete Session identity fail during
preparation rather than silently changing replay semantics. A Profile may derive contiguous zero-based ordinals
only from a declared authoritative source order, such as a conversation array position or SWE `created`. Explicit
ordinals must be unique and contiguous. If declared ordering facts tie and no other Profile-declared authoritative
field resolves them, the entire Session is rejected as `ambiguous_turn_order`; file names, Loader order, adjacency,
and Request identities are never implicit tie-breakers. Original ordering facts remain lineage.
