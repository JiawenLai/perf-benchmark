# 05 — 删除非 main 分支

**What to build:** 在集成验证通过后释放不再需要的 linked worktree，删除所有非 `main` 本地分支，并确认本地只剩 `main`。

**Blocked by:** 04 — 集成验证与最终 review

**Status:** ready-for-agent

- [ ] 非 main worktree 已安全释放且没有未提交项目改动
- [ ] 所有非 main 本地分支已删除
- [ ] `git branch` 只显示 `main`
- [ ] `main` 保留全部合并历史且工作树干净（`.codex/` 可继续未跟踪）
