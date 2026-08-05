# 04 - Remove Parallel Plugin Configuration Authority

**What to build:** Contract the migration by removing obsolete parallel Plugin config execution paths,
leaving frozen bindings as the sole Plugin authority for Selection and Trial Preparation.

**Blocked by:** 02 - Migrate Selection Plugin Execution; 03 - Migrate Trial and Warmup Planner Execution.

Status: resolved

- [x] No migrated caller passes a second Plugin config to execute a Selector, Orderer, Trial Planner, or Warmup Planner.
- [x] Mismatch validation is no longer duplicated across callers.
- [x] Import-boundary and public-surface tests reject the retired parallel authority.
- [x] Selection and Trial manifests still contain complete, matching Plugin facts.

## Answer

The migration-only `legacy` parameter and optional registry-backed execution paths were deleted.
Composition helpers remain separate from binding-only execution services.
