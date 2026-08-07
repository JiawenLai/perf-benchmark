# 01 — Persist stage outcomes and Preparation Executions

**What to build:** Give Workload Preparation one auditable lifecycle so every successful or failed attempt publishes a sanitized status identity before later artifact contracts are changed.

**Blocked by:** None — can start immediately.

**Status:** claimed

- [ ] A Preparation Execution identity and running status exist before source payload processing begins.
- [ ] Successful preparation publishes exactly one immutable success reference and records its produced artifact identities.
- [ ] Failed preparation raises a typed failure carrying the persisted execution identity and sanitized diagnostics reference, without returning a mixed partial-success object.
- [ ] Cancellation and cleanup retain the primary failure while recording any cleanup failure separately.
- [ ] Diagnostics and status records contain no prompt, response body, credentials, headers, or media bytes.
