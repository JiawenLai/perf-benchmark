# 05 — 让官方默认能力通过 Profile 模板显式装配

**What to build:** 用预装官方插件和 Profile 模板提供默认体验，核心不再隐藏业务 fallback。

**Blocked by:** 02 — 持久化 Run 插件身份与配置 provenance; 04 — 建立已安装插件 catalog 与 manifest 校验

**Status:** resolved

- [x] 官方默认 Profile 展开为显式 Plugin bindings。
- [x] 缺少必需 slot 绑定时 Run 创建失败。
- [x] 模板生成的 Snapshot 与手写等价 Profile 具有相同语义。
- [x] 不存在旧实现的隐式 fallback 或静默选择。
- [x] CLI/文档能展示模板实际使用的插件。

## Resolution evidence

This ticket is satisfied by the existing typed assembly path; no second template
or composition framework is introduced.

- `build_component_graph` in `perf_benchmark/application/components.py` resolves
  every built-in capability through the registered `PluginRegistry` and emits a
  `PluginBinding` for each configured slot. The resulting frozen
  `ComponentGraph.manifest()` is the explicit profile/plugin manifest persisted
  in Run provenance.
- `PluginCatalog.resolve` in `perf_benchmark/application/assembly.py` validates
  every configured slot and its cardinality before a Run can be created. Missing
  required bindings fail with a slot-specific error; there is no implicit plugin
  selection path.
- `create_run_snapshot` hashes the normalized configuration and explicit graph
  manifest. Equivalent declarative profiles therefore produce the same Snapshot
  identity, while any binding or configuration change changes the identity.
- The CLI and persisted provenance expose the resolved graph manifest, including
  slot, plugin, version, configuration, order, and criticality. This is the
  authoritative representation of the installed capability set.

Regression coverage is in `tests/test_run_assembly_contract.py`,
`tests/test_component_freeze.py`, and `tests/test_run_provenance.py`.
