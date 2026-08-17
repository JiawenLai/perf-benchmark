# 04 — 建立已安装插件 catalog 与 manifest 校验

**What to build:** 让 Plugin Host 从受控 installed/allowlisted catalog 发现插件并校验 manifest，而不是扫描任意环境或执行远程 URL。

**Blocked by:** 01 — 用现有内建路径创建冻结 Run Snapshot

**Status:** resolved

- [x] Manifest 校验 pluginId、版本、runtime、provided/required contract、config schema 和权限。
- [x] 未安装、未 allowlist、摘要不符或 contract 不满足的插件在 Run 前失败。
- [x] Profile 不能引用任意远程代码地址。
- [x] Catalog 输出可供 Web/CLI 查询。
- [x] 安装包摘要和来源可进入 Run provenance。

## Resolution evidence

Commits `0a6c331` and `e43fe2b` add typed manifest metadata, deterministic
installed catalog output, explicit allowlisting, content-digest and contract
checks, and rejection of remote manifest sources before Run creation.
`tests/test_plugin_catalog.py` and `tests/test_run_assembly_contract.py` cover
catalog queries, invalid manifests, allowlist/digest failures, and provenance.
