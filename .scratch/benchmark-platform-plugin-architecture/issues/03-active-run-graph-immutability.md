# 03 — 阻止活动 Run 的插件图发生变化

**What to build:** 保证一个已创建 Run 的插件绑定、配置和 ComponentGraph 在所有 Trial 期间不可变，同时允许新 Run 使用新插件。

**Blocked by:** 01 — 用现有内建路径创建冻结 Run Snapshot; 02 — 持久化 Run 插件身份与配置 provenance

**Status:** resolved

- [x] 活动 Run 中修改 Registry、Binding、配置或 Graph 会显式失败。
- [x] 安装/启用新插件不会改变已有 Run Snapshot。
- [x] 新 Run 可以解析不同插件图。
- [x] 多 Trial Run 的所有 Trial 使用同一冻结图。
- [x] 测试证明 Web 控制面变化不会替换执行面插件。

## Resolution evidence

Commit `96a3db7` freezes slot bindings and configuration in each Run Snapshot,
while registry/catalog changes remain visible only to later Runs.
`tests/test_component_freeze.py` and `tests/test_runtime_graph_handoff.py`
cover mutation rejection, multi-Trial reuse, new-Run resolution, and execution
handoff independent of Web/control-plane changes.
