# Domain Modeling Assets

This repository uses a single domain context.

## Before exploring

- Read the root `CONTEXT-MAP.md`, then `.agents/domain/CONTEXT.md`.
- Read ADRs under `.agents/domain/adr/` that affect the area being changed.
- If either location is absent, proceed without requiring it to be created.

## Vocabulary

Use domain terms as defined in `.agents/domain/CONTEXT.md` in issue titles, specifications,
tests, diagnostics, and implementation.

Do not silently introduce synonyms for established concepts. When a required
concept is missing or overloaded, record it for `/domain-modeling`.

## Decisions

Surface conflicts with an existing ADR explicitly. Do not silently override an
accepted decision.

When two accepted ADRs conflict, the **higher ADR number** is authoritative.
Update the losing ADR's header to `status: superseded` with `superseded_by: ADR-NNNN`
(and optionally a one-line pointer). Do not delete the losing body; keep it for audit.
An ADR without a status field is not "later" until it is marked `accepted`.
Duplicate numbers must be renumbered before applying later-wins.

## Layout

- Context discovery: `/CONTEXT-MAP.md`
- Domain context and glossary: `/.agents/domain/CONTEXT.md`
- Architecture decisions: `/.agents/domain/adr/`
- Engineering skill configuration: `/.agents/domain/`

## Publication Boundary

All domain-modeling and grilling artifacts belong under `/.agents/domain/`. Never create `docs/adr/` or
`docs/agents/`; `docs/` is reserved for user-facing product documentation and must not link internal ADRs.
