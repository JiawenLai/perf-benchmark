# 17 - Remove Legacy Dataset Pipeline and Add Migrations

**What to build:** Contract the old dataset architecture after all callers use DatasetPreparer and canonical
structures, and provide explicit migration errors for retired configuration names.

**Blocked by:** 06 - Migrate Remaining Built-in Profiles; 16 - Canonical-only Downstream Migration.

**Status:** ready-for-agent

- [ ] The mandatory Reader/Normalizer/Builder graph and its public configuration are removed.
- [ ] Synthetic Reader registration and generated source descriptors are removed from all generation paths.
- [ ] Profile-owned Reader wrapping, raw OpenAI request wrappers, and runtime normalization/deserialization
      paths are removed.
- [ ] Untyped capability dictionaries and built-in-only dataset registries are replaced by typed Definitions
      and entry-point catalogs.
- [ ] Retired `dataset.normalizer`, `dataset.adapter`, `dataset.builder`, and old generation names fail with
      explicit migration guidance rather than runtime aliases.
- [ ] No downstream module imports raw dataset representations, Profiles, or Record Normalizers.
- [ ] Tests tied only to deleted private seams are removed after equivalent DatasetPreparer or Definition
      conformance coverage exists.
