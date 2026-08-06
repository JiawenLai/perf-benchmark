# 04 — 统一 Dataset Statistics 配置语义

**What to build:** 让 dataset operator 能从 Benchmark Case 或直接 dataset 参数获得一致的 Dataset Statistics，并显式控制 independent/conversation unit 语义。

**Blocked by:** 03 — 简化 Run 配置入口与帮助

**Status:** resolved

- [x] `stats --config` 只投影并校验统计所需的 dataset/workload 语义，不要求无关 target、results 或 quality 字段。
- [x] `stats` 可仅使用直接 dataset 参数运行，并复用 `run` 的配置值解析和覆盖规则。
- [x] `--config` 与直接参数同时出现时，直接 dataset 参数覆盖对应 TOML 值。
- [x] adapter 只支持一种 unit kind 时自动选择兼容 builder。
- [x] adapter 同时支持 independent 和 conversation 时，direct stats 必须显式指定 builder。
- [x] 删除按 adapter 名称维护的会话/独立请求判断列表。
- [x] Dataset Statistics 不访问目标服务，并继续有界抽样、报告 rejected units 和可选 HTML artifact。

## Answer

`stats` 现使用 dataset/workload 投影和 Adapter capability，并保留有界统计与 HTML 产物。
