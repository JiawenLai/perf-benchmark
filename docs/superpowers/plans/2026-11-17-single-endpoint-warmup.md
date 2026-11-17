# Single-endpoint prefix warmup implementation plan

> Execute natively in this side conversation; no subagents. Use test-driven-development and verification-before-completion.

**Goal:** Warm the same prefix pool as the formal workload through its configured inference service URL, with adjacent copies and independently bounded concurrency.

**Architecture:** Keep the existing preparation stage, dataset/token-prefix sources and one Run YAML. Remove direct destination routing and its public override; the inference service owns DP routing. Monitor targets remain read-only metrics endpoints. Preserve cancellation, resource release and the formal measurement boundary.

**Tech Stack:** Python/asyncio, existing Rust HTTP runtime, SQLite/Parquet and React.

**Spec:** The user's approved plan and correction on 2026-11-17: finish the warmup equivalence work; use only the inference service URL and never address backend ranks.

## Constraints

- Preserve the original shared dirty worktree; work in the already-tested independent checkout.
- No second Run, duplicate metrics, new dataset-specific generator, or request timing changes.
- Use the same selected prefix pool for fill and formal inputs, existing corpus generation where needed, and cycle-0 salt.
- Input-major repeated jobs (`A,A,B,B`) and configurable concurrency 1..32; no rank coverage claims from client delivery.
- Remove obsolete destination config/API, examples and UI; reject the old config instead of providing a compatibility path.
- No server deployment or GPU load for this change; mock verification does not prove live speedup.

## Review focus

- A metrics URL must never receive readiness or inference requests.
- Repeated or already-expanded dataset rows must retain their content/count without extra replication.
- Shared ingress may route all copies to one rank or evict prefixes; delivery must remain separate from residency.
- Failure/cancellation must stop new dispatch before cleanup and prevent formal traffic.
- Old result metadata must not silently compare as the new policy; update artifact schema and dispatch-order facts.

## Tasks

- [x] Add failing single-ingress, adjacent-copy, bounded-concurrency, obsolete-config and same-pool mock tests.
- [x] Remove `ExecutorTrial.preparation_base_url`, destination config/facts and multi-runtime routing; retain only the same-service Chat-to-Completions protocol adaptation.
- [x] Dispatch input then repeat, preserve known usage/partial coverage and publish the new policy through schema, readers, comparison and UI.
- [x] Replace direct-rank examples and current documentation with single-service templates; cover generated token-prefix and supplied Chat prefix-pool inputs.
- [x] Run focused regression, `uv lock --check`, full Python with executor coverage, frontend tests/build and diff checks; inspect scope and record evidence.
- [ ] Resolve the full-suite C1000 transport-integrity failure before merging and verifying master.

Delivery follows the user's earlier explicit instruction for this warmup work: validate, commit, create and merge the PR. Preserve the original dirty checkout and perform delivery from the isolated checkout. The implementation is ready for a draft PR; merge remains pending because the full run was not green. See the [validation record](../../research/single-endpoint-warmup-validation-2026-11-17.md).
