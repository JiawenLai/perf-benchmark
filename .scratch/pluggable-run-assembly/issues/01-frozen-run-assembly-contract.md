# 01 — 建立冻结的 Run 装配契约

**What to build:** 建立一条可以严格解析新 TOML 并冻结 Slot/Plugin 绑定的装配骨架，使后续垂直切片可以逐类迁移而不重新发明 Registry 和 manifest 语义。

**Blocked by:** None — can start immediately

Status: resolved

- [x] 新装配契约统一使用 `Slot` 后缀，内建实现统一使用 `Plugin` 后缀。
- [x] 单绑定和有序多绑定具有显式 cardinality 校验。
- [x] Plugin catalog 在 bootstrap 后冻结，Run `ComponentGraph` 在解析后深冻结。
- [x] Binding 记录 Slot、Plugin name/version、规范化配置、顺序和 criticality。
- [x] 新严格配置骨架使用业务路径表示 Slot，`kind` 表示 Plugin。
- [x] 未知 Plugin、未知字段、非法绑定数量和运行期 Registry 修改都显式失败。
- [x] 本 ticket 不切换公开 CLI，也不保留任何最终公开兼容层。
- [x] 行为测试通过装配和 manifest seam 验证深冻结与确定性。

## Answer

Implemented through strict Slot/Plugin configuration, the frozen ComponentGraph, canonical
selection/allocation, protocol assembly, Trial planning, and post-run execution paths. Focused
assembly tests cover deterministic identity, compatibility validation, and failure-before-I/O.
