# 03 — 持久化 API Key Slot 诊断并完成安全边界

**What to build:** 将 API Key Slot 的实际发送 attempt 使用次数作为脱敏诊断事实，覆盖成功、失败和重试并排除未发送请求；确保任何 Key 值、Header 值或可逆指纹不进入日志、provenance、结果库和报告，并完成 API Key Pool 的操作文档与整体验收。

**Blocked by:** 01 — 建立 API Key Set 与 round-robin 请求认证；02 — 增加可复现的加权 random API Key Selection Policy.

**Status:** ready-for-agent

- [ ] 每个实际发送的 attempt 按 API Key Slot 计数；失败和重试计数，取消/过期/拒绝且未发送的请求不计数。
- [ ] 诊断只暴露槽位序号和计数，不暴露 Key 内容、Header 值或可逆指纹。
- [ ] 日志、Run provenance、Fact Store、Result Projection、导出报告和错误诊断均通过 secret-safety 测试。
- [ ] 无 Key 模式不产生槽位统计；统计不改变性能指标计算。
- [ ] 文档覆盖两种环境变量、策略/权重、校验失败、Header 优先级、冻结生命周期和安全边界。
- [ ] 运行完整测试套件并完成最终代码审查。
