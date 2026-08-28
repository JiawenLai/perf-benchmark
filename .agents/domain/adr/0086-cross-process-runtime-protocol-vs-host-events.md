# ADR 0086 — Cross-process Runtime Protocol vs Host Events

- Status: accepted
- Date: 2026-08-26

## Context

The Chassis live load path already follows typed scheduling command → applied state
transition → immutable Host Event (`EventEnvelope`). Separately, `RuntimeCommand` /
`RuntimeEvent` exist as a transport-neutral Coordinator ↔ Runtime Adapter wire
(cross-process / multi-language). Issue notes once claimed a full fake-subprocess
lifecycle; only shape tests existed. Collapsing Host Events into `RuntimeCommand`
would erase typed fact payloads and conflict with ADR 0082.

## Decision

Keep three distinct layers:

1. **SchedulingCommand** — in-process policy → LoadEngine apply.
2. **RuntimeCommand / RuntimeEvent** — cross-process Adapter protocol only
   (START/HEALTH/EXECUTE/CANCEL/STOP and READY/…/EXITED), with parse/validate and
   loopback peers for tests.
3. **EventEnvelope (Host Event)** — Chassis fact plane after apply; reducer,
   ingestion, and Online Observation consume these.

Adapter wire events may later *inform* Host Event publication; they must never
replace `EventEnvelope` on the live load path.

## Consequences

- Do not rewrite `EventPublisher`, LoadEngine publish sites, or fact ingestion to
  speak `RuntimeCommand`.
- In-process `RuntimeAdapter.execute` remains the live Attempt port until a real
  out-of-process Adapter is wired on top of this protocol.
- CONTEXT glossary must disambiguate “Runtime Command/Event Flow” (Chassis) from
  “Cross-process Runtime Protocol” (Adapter wire).
