# 02 — 持久化 Run 插件身份与配置 provenance

**What to build:** 在 Run 的 Persisted Run Facts 中记录可重建插件图所需的身份、配置和输入指纹。

**Blocked by:** 01 — 用现有内建路径创建冻结 Run Snapshot

**Status:** resolved

- [x] Run 记录 Slot、Plugin ID、版本、contract、顺序、criticality 和规范化配置摘要。
- [x] 记录 graph hash、Profile 身份、数据/协议/Runtime 指纹和 Global Seed。
- [x] secret、prompt、response 和私有 payload 不进入 provenance。
- [x] 相同 Snapshot 产生相同 provenance identity。
- [x] provenance 可由结果查询和诊断读取，不依赖内存对象。

## Resolution evidence

Commit `b95ef8e` adds immutable `RunProvenance`, deterministic identity and
sanitized persistence in Run Facts. `tests/test_run_provenance.py` covers
binding metadata, fingerprints, secret/payload redaction, identity stability,
and database-backed reads.
