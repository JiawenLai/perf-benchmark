# 02 — 迁移数据准备 Plugin 装配

**What to build:** 让使用者通过 Reader、Adapter、Transform 和 Builder 的新配置完成全部现有数据准备能力，同时保持 prepared dataset 有界、原子和可复现。

**Blocked by:** 01 — 建立冻结的 Run 装配契约

Status: resolved

- [x] Reader 只负责物理 source，Adapter 只负责记录 schema，Builder 只负责 Workload Unit 语义。
- [x] 现有 JSON/JSONL/Directory/CSV/XLSX/Arrow/Parquet/HuggingFace/synthetic 能力均可通过新装配解析。
- [x] 现有 Adapter、recipe、single-record Transform 和 Independent/Conversation Builder 均完整迁移。
- [x] `dataset.adapter` 必须显式；Reader/Builder 默认只按已确认 capability 严格解析。
- [x] prepared cache identity 包含所有 Plugin name/version/config 和 tokenizer fingerprint。
- [x] 数据管道不使用全量 list、DataFrame 或整表转换。
- [x] 相同 source/config/seed/dependency 产生确定 prepared identity。
- [x] 不新增 source limit 或任何数据格式能力。

## Answer

Implemented through strict Slot/Plugin configuration, the frozen ComponentGraph, canonical
selection/allocation, protocol assembly, Trial planning, and post-run execution paths. Focused
assembly tests cover deterministic identity, compatibility validation, and failure-before-I/O.
