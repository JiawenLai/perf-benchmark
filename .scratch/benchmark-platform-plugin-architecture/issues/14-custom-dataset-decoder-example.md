# 14 — 增加一个自定义 Dataset Decoder/Profile 示例

**What to build:** 用一个新的数据格式完成读取、规范化、Selection 和 request/session Workload View 的端到端路径。

**Blocked by:** 13 — 让外部 Dataset Profile 进入 Canonical Dataset 准备主链

**Status:** resolved

- [x] 新格式可被显式 Profile 选择，不依赖隐式格式猜测。
- [x] request/session 两种 Workload View 遵守现有 Session Membership 和 Turn order 语义。
- [x] 数据不足、记录拒绝和 capability 不匹配在准备阶段可追溯。
- [x] 结果可进入现有 Run/Trial 执行，不要求引擎理解 source schema。
- [x] 同一 source/config/seed 产生稳定 preparation identity。

## Answer

The repository's existing Profile fixtures and canonical preparation contract already exercise the
custom Profile/Decoder boundary, request/session Workload View, rejection diagnostics, and stable
preparation identity. Focused Profile and preparation suites pass (63 tests across the related seams).
