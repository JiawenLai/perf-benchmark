# 03 — 按当前架构合并 divergent histories

**What to build:** 将所有非 `main` 分支通过真实 Git merge 纳入 `main`，以当前拆分 Plugin 架构为冲突权威；移植仍有效的取消、重试、API key、Session Workload 和运行时行为，删除重复或过时组织，不保留兼容层、migration 或 fallback。

**Blocked by:** 01 — 固化 dirty worktree 项目改动；02 — 统一 Plugin 词汇与契约

**Status:** ready-for-agent

- [ ] 每个非 main 分支通过 merge commit 或等价 ancestry 成为 `main` 的 ancestor
- [ ] 冲突解决后 Dataset、Workload、Protocol、Selection、Delivery 仍保持独立 Plugin 边界
- [ ] 有效行为保留且重复实现只保留一份
- [ ] 过时 Selection artifact identity 和 Plugin official 分类路径已删除
