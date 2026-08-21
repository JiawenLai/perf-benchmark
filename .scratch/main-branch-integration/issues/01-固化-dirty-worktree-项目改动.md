# 01 — 固化 dirty worktree 项目改动

**What to build:** 将所有包含项目代码、测试、文档、规范或 ADR 的 dirty worktree 内容固化为可追踪提交，并为 detached worktree 创建临时集成分支；本机 `.codex/` 元数据不进入提交，现有备份 stash 保持不变。

**Blocked by:** None — can start immediately

**Status:** ready-for-agent

- [ ] main worktree 的项目改动已提交，`.codex/` 保持未跟踪
- [ ] cancel-2 worktree 的项目改动已提交
- [ ] detached worktree 的项目改动已通过临时分支提交
- [ ] 现有 stash 未被应用、删除或改写
