# 02 — 统一 Plugin 词汇与契约

**What to build:** 让所有 Plugin 使用同一套身份、Host contract、Catalog discovery、生命周期和 conformance 规则；移除 Plugin 分类语境中的 `official` 命名，保留 `builtin/` 身份命名空间，并保留与上游官方 SDK 相关的准确表述。

**Blocked by:** 01 — 固化 dirty worktree 项目改动

**Status:** ready-for-agent

- [ ] Plugin 源码、测试、文档、spec、ticket、ADR 不再以 official 区分插件类型
- [ ] `builtin/` 仍是插件身份命名空间且不产生特权或 fallback
- [ ] Session Workload 配置通过 Plugin-owned strict schema 保持完整
- [ ] Selection 不再拥有 artifact identity
