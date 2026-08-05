# 06 — Observe bounded measured-phase client peaks

**What to build:** Observe client resource pressure throughout measured execution with bounded state, then qualify the Trial using the measured peak rather than a pre-run snapshot. Operators can distinguish client saturation from target saturation without turning diagnostics into another load source.

**Blocked by:** None — can start immediately.

Status: resolved

- [x] A measured-phase observer captures FD baseline, final value, peak count, limit, and peak utilization.
- [x] A transient FD peak that recovers before Trial completion still participates in the configured client-health threshold.
- [x] Unsupported FD count/limit APIs produce an explicit unavailable status and reason rather than zero utilization or a healthy default.
- [x] Sampling retains only bounded scalar/high-water state and uses at most one lifecycle task per measured Trial; retained memory is independent of Logical Request count and Trial duration.
- [x] Sampling frequency and work are bounded so FD observation cannot materially scale with request rate.
- [x] Observer shutdown runs on normal completion, protocol failure, persistence failure, and cancellation without leaking tasks or masking the primary error.
- [x] Connector acquisition wait, pool utilization/high-water, socket availability where supported, event-loop and dispatch lag, CPU, RSS, result-queue pressure, and feed starvation remain distinct diagnostics.
- [x] Version-sensitive transport details are isolated behind the transport diagnostics interface and degrade to unavailable when unsupported.
- [x] Client-health qualification and persisted diagnostics identify the exact observed value, configured threshold, pass/fail state, and unavailable reason for each check.
- [x] Tests deterministically inject a high mid-Trial sample and lower final sample, verify disqualification, and prove observer cleanup on every terminal path.
- [x] Console/HTML diagnostic output exposes peak versus baseline without presenting unavailable platform data as zero.

## Answer

Implemented and verified through the canonical request lifecycle, frozen bindings, fresh-schema
SQLite, transactional projection, and append-only post-process execution seams. The final acceptance
evidence is summarized in this effort's `map.md`.
