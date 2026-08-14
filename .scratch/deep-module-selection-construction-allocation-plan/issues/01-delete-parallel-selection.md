Status: complete
Type: task
Blocked by: none

# Delete Parallel Selection

Remove the obsolete parallel Selection implementation and downstream helpers/tests. Verify that production
imports and code-size gates reference only canonical Selection. Preserve the canonical typed Selection policy
semantics and do not add compatibility aliases, migrations, or fallbacks.

Acceptance:
- Deleted modules and tests are no longer importable or named by live architecture checks.
- Canonical Selection remains the only production path and its focused tests pass.
- No unrelated files are changed.
