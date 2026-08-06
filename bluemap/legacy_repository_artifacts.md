# Legacy Repository Artifact Scope

本账本用于回答“是否完全替代旧仓库”，不把离线脚本和发行资产混入 benchmark runtime 架构。

| Legacy assets | Status | New owner / decision |
|---|---|---|
| `main.py`, `version.py`, `config_schema.json` | replaced | package CLI、`perf_benchmark.__version__`、`schema` 子命令 |
| `requirements.txt` | replaced | `pyproject.toml` + `uv.lock` |
| `Dockerfile`, `pack.sh`, `helm/model-perf/` | replaced | 无凭据的 amd64/arm64 Docker image archive 与两套架构绑定 Helm 包；当前 Chart 路径和名称统一为 helm/perf-benchmark/ |
| `model_perf.spec`, `perf-benchmark.spec` | retired | 冻结可执行文件只能运行在构建主机对应的 OS/CPU，0.4.0 起不再作为交付物；统一使用双架构 Linux 容器 |
| `scripts/convert_to_openai_messages.py` | retired | 数据集离线转换不属于 benchmark 引擎；输入应由 Reader/Adapter 直接映射为统一请求抽象 |
| `scripts/preprocess_longbench.py`, `scripts/zhuge_to_loogle.py` | retired | LongBench/Loogle 等公开格式只保留运行时 Adapter；模板展开、合并和去重留在数据集生产流程 |
| `scripts/assign_swe_token_names_openai.py`, `scripts/fix_missing_tool_parameters.py` | retired | token 分组和缺失字段修复属于数据质量准备，不在重构版写回数据集 |
| `scripts/desensitize_system_prompt.py` | retired | 数据集内容脱敏由数据提供方完成，benchmark 不修改输入内容 |
| `scripts/analyze_system_prompt_distribution.py`, `scripts/match_swe_bench_distribution.py` | retired | system prompt 分布加工和匹配不属于压测引擎 |
| `scripts/generate_sznsh_500.py` | retired | XLSX 重采样和扰动属于数据生产，不进入 benchmark CLI 或运行时 |
| `scripts/gen_exports.py`, `scripts/gen_formal_report.py`, `scripts/gen_report_md.py`, `scripts/gen_slo_summary.py` | replaced | `export` 的共享 comparison query 生成 bounded CSV/XLSX/HTML、百分比变化和 SLO 最大并发；`run-plan` 批量执行报告 jobs |
| `scripts/find_comparison_pairs.py`, `scripts/gen_sh.py` | replaced | `discover-comparisons` 分批读 MySQL metadata，用临时 SQLite 为每组选最新 candidate/customized baseline，再生成不含密码的 `run-plan` JSON；计划支持 typed overrides 和 dry-run |
| `scripts/sqlite_to_mysql.py` | replaced | `sync-remote` 接受 canonical SQLite，增量导入后通过 transactional outbox 和幂等远端 projection 同步（当前 sink 为 MySQL） |
| `_check_prefix.py`, `_test_imp.py` | retired | ad-hoc diagnostic files，不是产品入口 |
| `diagrams/`, `release*.md` | archival | 历史文档，不是运行时能力 |

旧资产清单已逐项有 `replaced`/`retired`/`archival` 决策并由测试防止遗漏。当前发布流程
对 linux/amd64 与 linux/arm64 镜像执行版本和资源 smoke，并生成分别带架构镜像 tag 与
node selector 的 Helm 包。历史冻结二进制验收只作为迁移记录，不再进入当前发行物。
