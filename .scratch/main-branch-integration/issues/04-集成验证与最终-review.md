# 04 — 集成验证与最终 review

**What to build:** 对合并后的 `main` 执行完整工程验证和最终 Standards/Spec review，确认插件拆分、完整 Session Workload、Selection identity 删除、取消重试和 API key 行为没有回归。

**Blocked by:** 03 — 按当前架构合并 divergent histories

**Status:** ready-for-agent

- [ ] Ruff 通过
- [ ] `compileall` 通过
- [ ] 全套非 E2E 测试通过
- [ ] 最终 Standards/Spec review 无未解决高优先级问题
