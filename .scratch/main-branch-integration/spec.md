# Main Branch Integration

Status: ready-for-agent
Type: task

## Problem Statement

The repository has useful work distributed across `main`, several divergent local branches, two dirty linked
worktrees, and one dirty detached worktree. Some histories contain alternative implementations of capabilities
that are already present on `main`, while uncommitted work overlaps the current Plugin architecture. Blindly
merging every tree would either lose uncommitted work, restore superseded organization, duplicate behavior, or
leave an unverifiable branch history.

The Plugin vocabulary also incorrectly classifies implementations as official or non-official. Every Plugin uses
the same Host contracts, discovery path, lifecycle, and conformance rules. The `builtin/` prefix is an identity
namespace for Plugins shipped with this distribution, not a separate Plugin category.

## Solution

Preserve every local branch's ancestry and all project work from dirty worktrees, then integrate them into
`main` with real merge commits. First commit each dirty project's work on its existing branch; place detached
work on a temporary integration branch. Exclude local Codex environment metadata and leave the existing backup
stash untouched. A change may be omitted from the final tree only when its behavior or project artifact is proven
equivalent to content already retained, but its source branch must still become an ancestor of `main`.

Treat the current `main` architecture plus the completed split Plugin packages as authoritative. Port still-useful
behavior from divergent histories into those boundaries, and delete superseded organization without compatibility
layers, migrations, aliases, or fallbacks. Remove `official` only where it classifies Plugins; retain unrelated
references to an upstream project's official SDK. Keep the `builtin/` Plugin identity namespace.

Verify configuration through the public Definition compiler, exercise the minimal Plugin execution through the
public benchmark runner, retain cancellation and retry qualification at the Load Engine trial boundary, and retain
API key qualification at the protocol client boundary. Run Ruff, Python bytecode compilation, and the complete
non-E2E test suite on the integrated `main`. Perform a final Standards and Spec code review. Delete every non-main
local branch only after verification passes and Git proves each branch tip is an ancestor of `main`.

## User Stories

1. As a maintainer, I want every local branch represented in `main` ancestry, so that no completed history is silently discarded.
2. As a maintainer, I want divergent branches merged with real merge commits, so that their provenance remains auditable.
3. As a maintainer, I want dirty work committed before integration, so that uncommitted project work cannot be overwritten by a merge.
4. As a maintainer, I want detached work placed on a temporary branch, so that it has a durable identity during integration.
5. As a maintainer, I want the temporary branch deleted after successful integration, so that only `main` remains.
6. As a maintainer, I want local Codex environment metadata excluded, so that machine-specific settings do not become product artifacts.
7. As a maintainer, I want the existing backup stash left unchanged, so that historical recovery material is not mistaken for new work.
8. As a maintainer, I want current `main` architecture to resolve structural conflicts, so that old organization does not displace the accepted design.
9. As a maintainer, I want the split Plugin packages to remain authoritative, so that Dataset, Workload, Protocol, Selection, and Delivery responsibilities stay modular.
10. As a maintainer, I want useful behavior from divergent work ported into current boundaries, so that architectural cleanup does not lose capabilities.
11. As a maintainer, I want equivalent duplicate changes represented only once in the final tree, so that integration does not create competing implementations.
12. As a maintainer, I want obsolete paths deleted without compatibility layers, so that the codebase has one current contract.
13. As a Plugin author, I want every Plugin governed by the same Host contracts and conformance rules, so that provenance does not imply privilege.
14. As a Plugin author, I want `official` removed from Plugin type, helper, test, module, and documentation names, so that the vocabulary matches the architecture.
15. As a Plugin author, I want the `builtin/` namespace retained, so that shipped Plugin identities do not collide with identities from other distributions.
16. As a reader, I want upstream official SDK wording retained where accurate, so that removing a Plugin classification does not make unrelated documentation less precise.
17. As an operator, I want complete Session Workload configuration to compile through Plugin-owned schemas, so that all session controls remain usable after integration.
18. As an operator, I want Selection to have no artifact identity, so that Selection remains a provenanced result rather than an Artifact identity boundary.
19. As an operator, I want response cancellation and Logical Request retry behavior preserved, so that integrated load execution retains its qualified lifecycle semantics.
20. As an operator, I want API key selection behavior preserved, so that integration does not regress credential dispatch.
21. As an operator, I want a minimal Plugin-composed benchmark to execute end to end, so that successful unit integration corresponds to a runnable system.
22. As a maintainer, I want Ruff to pass on integrated `main`, so that source and test code satisfy static checks.
23. As a maintainer, I want all Python modules to compile, so that import-time syntax errors are detected before branch cleanup.
24. As a maintainer, I want the complete non-E2E suite to pass, so that integration is qualified across the repository without requiring external systems.
25. As a maintainer, I want a final Standards and Spec review, so that passing tests do not conceal architectural or requirement regressions.
26. As a maintainer, I want branch deletion gated on both verification and ancestry checks, so that cleanup cannot erase unintegrated history.
27. As a maintainer, I want linked worktrees released safely before branch deletion, so that branch cleanup does not overwrite local files.
28. As a maintainer, I want only `main` to remain after successful cleanup, so that the repository has one authoritative local line of development.

## Implementation Decisions

- Every dirty worktree containing project work is committed before its branch participates in integration.
- Detached project work receives a temporary integration branch and a traceable commit before merging.
- Machine-local Codex environment metadata is neither committed nor deleted; it remains untracked in its current worktree.
- The existing backup stash remains untouched and is not treated as an additional branch or source of new changes.
- Every local branch is incorporated with Git ancestry, including a branch whose final file content is superseded or already equivalent elsewhere.
- Integration uses merge commits for divergent histories. Fast-forward ancestry is acceptable only where it still truthfully preserves the source history.
- The current `main` architecture and the split Plugin packages are authoritative when resolving structural conflicts.
- Useful behaviors are ported into current module boundaries. Superseded implementations, duplicate identities, compatibility adapters, aliases, migrations, and fallback paths are removed.
- Dataset, Workload, Protocol, Selection, and Delivery are source groupings around independently identifiable Plugins, not Plugin categories with distinct runtime rules.
- All Plugins use the same Host contracts, Catalog activation, discovery, lifecycle, and conformance model.
- `builtin/` remains the provenance namespace for Plugin identities shipped with this distribution; it grants no privilege and selects no fallback behavior.
- The term `official` is removed from Plugin-specific symbols, filenames, test names, module documentation, specifications, tickets, and ADR language.
- References to an upstream project's official SDK remain when they describe the SDK rather than a Plugin classification.
- Complete Session Workload configuration remains owned and validated by the corresponding Workload Plugin schemas.
- Selection carries provenance but no Artifact identity.
- Response cancellation, Logical Request retry, API key selection, credential boundaries, and runtime lifecycle behavior retained on `main` remain authoritative unless a divergent change supplies a demonstrably newer fix.
- Non-main branches are deleted only after their tips are ancestors of the verified `main` tip and linked worktrees no longer hold them.
- No remote branch or push operation is included because the repository has no configured remote.

## Testing Decisions

- Tests verify behavior through public interfaces rather than private helpers or structural mocks.
- Definition compilation is tested through `compile_mapping(...)`, covering Plugin activation, complete Session Workload controls, strict schemas, and absence of Selection Artifact identity.
- The minimal end-to-end Plugin composition is tested through `run_benchmark(...)`, covering Dataset, Selection, Workload, Protocol, and persisted completion facts.
- Cancellation, retry, timing, resource release, and Session lifecycle behavior continue to be tested through `LoadEngine.run_trial(...)` with deterministic collaborators.
- API key selection and dispatch behavior continue to be tested through the protocol client public boundary.
- Existing tests at those seams are preferred; no production interface is added solely to make integration testable.
- Integrated qualification consists of Ruff, `compileall`, and the full test suite excluding only tests marked E2E.
- Final review compares the integrated result against this specification and the repository's documented standards, including the no-compatibility and modularity constraints.
- Git ancestry checks are part of acceptance: every non-main branch tip must be reachable from `main` before deletion.

## Out of Scope

- Keeping compatibility with superseded Plugin organization, names, schemas, or Selection Artifact identity.
- Creating separate official, third-party, privileged, or default Plugin categories.
- Removing the `builtin/` Plugin identity namespace.
- Renaming unrelated references to official SDKs maintained by upstream projects.
- Committing or deleting machine-local Codex environment metadata.
- Applying or deleting the existing backup stash.
- Adding a remote, pushing branches, or creating a pull request.
- Running external-system E2E tests.
- Deleting linked worktrees that contain project work before that work is committed and integrated.

## Further Notes

- The repository's local Markdown issue tracker is authoritative for this integration effort.
- A final tree may omit a divergent implementation only after confirming that its required behavior is already present or has been ported into the authoritative architecture.
- Branch deletion is cleanup after acceptance, not a mechanism for resolving integration conflicts.
