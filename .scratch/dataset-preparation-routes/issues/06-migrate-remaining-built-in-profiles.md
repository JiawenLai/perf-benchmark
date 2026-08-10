# 06 - Migrate Remaining Built-in Profiles

**What to build:** Move completion, embedding, rerank, audio, production-trace, mapped independent, and
conversation Profiles onto the external Definition and canonical Record Normalizer contract so every
supported source schema has the same Profile seam as OpenAI Messages.

**Blocked by:** 04 - DatasetPreparer Source Route.

**Status:** ready-for-agent

- [ ] Each migrated Profile has one typed Definition with identity, version, capabilities, Probe, strict
      settings, and Normalizer factory.
- [ ] Built-in compatible schema variants use Profile-owned typed settings rather than host aliases or a
      new Plugin per dataset name.
- [ ] Independent and conversation Profiles emit canonical records with the declared unit kind and preserve
      source order, organization, tools, and media locators.
- [ ] Intentional filters produce Normalization Rejections and unexpected failures remain terminal.
- [ ] Profile-owned Reader wrapping and raw request wrappers are absent from migrated execution paths.
- [ ] Existing built-in fixtures pass through Profile conformance and DatasetPreparer behavior tests.
