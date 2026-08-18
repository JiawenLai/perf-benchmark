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

## Layout

- Context discovery: `/CONTEXT-MAP.md`
- Domain context and glossary: `/.agents/domain/CONTEXT.md`
- Architecture decisions: `/.agents/domain/adr/`
- Engineering skill configuration: `/.agents/domain/`

## Publication Boundary

All domain-modeling and grilling artifacts belong under `/.agents/domain/`. Never create `docs/adr/` or
`docs/agents/`; `docs/` is reserved for user-facing product documentation and must not link internal ADRs.
