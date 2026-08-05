# Domain Docs

This repository uses a single domain context.

## Before exploring

- Read the root `CONTEXT.md`.
- Read ADRs under `docs/adr/` that affect the area being changed.
- If either location is absent, proceed without requiring it to be created.

## Vocabulary

Use domain terms as defined in `CONTEXT.md` in issue titles, specifications,
tests, diagnostics, and implementation.

Do not silently introduce synonyms for established concepts. When a required
concept is missing or overloaded, record it for `/domain-modeling`.

## Decisions

Surface conflicts with an existing ADR explicitly. Do not silently override an
accepted decision.

## Layout

- Domain context and glossary: `/CONTEXT.md`
- Architecture decisions: `/docs/adr/`
- Engineering skill configuration: `/docs/agents/`
