# Issue tracker: Local Markdown

Issues and specs for this repository live as Markdown files under `.scratch/`.

## Conventions

- One feature per directory: `.scratch/<feature-slug>/`
- The specification is `.scratch/<feature-slug>/spec.md`
- Implementation tickets are individual files under
  `.scratch/<feature-slug>/issues/<NN>-<slug>.md`
- Ticket numbers start at `01`
- Triage state is recorded in a `Status:` line near the top
- Comments are appended under a `## Comments` heading

## Publishing

When a skill says "publish to the issue tracker", create the corresponding file
under `.scratch/<feature-slug>/`.

## Fetching

When a skill says "fetch the relevant ticket", read the referenced file under
`.scratch/`.

## Dependencies

Tickets declare dependencies using:

`Blocked by: NN, NN`

A ticket is unblocked when every listed ticket has `Status: resolved`.

## Wayfinding

- Map: `.scratch/<effort>/map.md`
- Child ticket: `.scratch/<effort>/issues/<NN>-<slug>.md`
- Ticket type: `Type: research|prototype|grilling|task`
- Claim: set `Status: claimed` before starting work
- Resolve: append an `## Answer`, set `Status: resolved`, and update the map
