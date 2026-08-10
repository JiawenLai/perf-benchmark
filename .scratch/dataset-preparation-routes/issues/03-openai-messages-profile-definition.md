# 03 - OpenAI Messages Profile Definition

**What to build:** Publish the existing OpenAI Messages compatibility contract as a typed external Profile
Definition and make one exact source fixture normalize into canonical records through the new contract.

**Blocked by:** 02 - External Local Loader Definition.

**Status:** ready-for-agent

- [ ] The Profile Definition is discovered through the fixed Profile entry-point group and owns its strict
      settings, capabilities, Probe, and Record Normalizer factory.
- [ ] The required mapping is exactly `id`, `messages`, `usage.prompt_tokens`,
      `usage.completion_tokens`, `token_name`, and `created`.
- [ ] Missing or invalid required values and duplicate source request identities terminate preparation.
- [ ] No `or` chain or fallback accepts `request_body`, `response_body.usage`, `user_id`, `created_at`,
      `source_ref`, or generated IDs in place of the required fields.
- [ ] `tools` and `response_body_content` are preserved as canonical Tool Definitions/Calls and Historical
      Response respectively, without Provider wire validation.
- [ ] Profile conformance tests cover exact mappings, field order, optional structures, and payload-free
      evidence.
