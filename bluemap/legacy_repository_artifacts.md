# Legacy Repository Artifact Scope

本账本用于回答“是否完全替代旧仓库”，不把离线脚本和发行资产混入 benchmark runtime 架构。

| Legacy assets | Status | New owner / decision |
|---|---|---|
| `main.py`, `version.py`, `config_schema.json` | replaced | package CLI、`perf_benchmark.__version__`、`schema` 子命令 |
| `requirements.txt` | replaced | `pyproject.toml` + `uv.lock` |
| `Dockerfile`, `pack.sh`, `helm/model-perf/` | replaced | 无凭据的 amd64/arm64 Docker image archive 与两套架构绑定 Helm 包；当前 Chart 路径和名称统一为 helm/perf-benchmark/ |
| `model_perf.spec`, `perf-benchmark.spec` | retired | 冻结可执行文件只能运行在构建主机对应的 OS/CPU，0.4.0 起不再作为交付物；统一使用双架构 Linux 容器 |
| `scripts/convert_to_openai_messages.py` | replaced | `normalize` 复用 typed reader/normalizer 和外存 prepared DB，支持 tool 修复、稳定 token 分组、system 脱敏和 limit |
| `scripts/preprocess_longbench.py`, `scripts/zhuge_to_loogle.py` | replaced | `convert-longbench` 逐行模板展开；`convert-zhuge-loogle` 逐文件转换，去重使用临时 SQLite |
| `scripts/assign_swe_token_names_openai.py`, `scripts/fix_missing_tool_parameters.py` | replaced | `normalize --assign-token-name` 使用首条 user 内容哈希稳定分组；导出同时补齐缺失 function parameters，全程逐条处理 |
| `scripts/desensitize_system_prompt.py` | replaced | `normalize --desensitize-system` 对 system 文本块逐条脱敏，并保留嵌套内容结构 |
| `scripts/analyze_system_prompt_distribution.py`, `scripts/match_swe_bench_distribution.py` | replaced | `profile-system-prompts` 用 SQLite 聚合并输出兼容分布 JSON；`match-system-prompts` 按 token hash 稳定匹配，不保存全量分组 |
| `scripts/generate_sznsh_500.py` | replaced | `resample-xlsx` 以 read-only/write-only workbook 和 SQLite 源行池扩充目标 sheet，并按指标列保持有界扰动 |
| `scripts/gen_exports.py`, `scripts/gen_formal_report.py`, `scripts/gen_report_md.py`, `scripts/gen_slo_summary.py` | replaced | `export` 的共享 comparison query 生成 bounded CSV/XLSX/HTML、百分比变化和 SLO 最大并发；`run-plan` 批量执行报告 jobs |
| `scripts/find_comparison_pairs.py`, `scripts/gen_sh.py` | replaced | `discover-comparisons` 分批读 MySQL metadata，用临时 SQLite 为每组选最新 candidate/customized baseline，再生成不含密码的 `run-plan` JSON；计划支持 typed overrides 和 dry-run |
| `scripts/sqlite_to_mysql.py` | replaced | `sync-remote` 接受 canonical SQLite，增量导入后通过 transactional outbox 和幂等远端 projection 同步（当前 sink 为 MySQL） |
| `_check_prefix.py`, `_test_imp.py` | retired | ad-hoc diagnostic files，不是产品入口 |
| `diagrams/`, `release*.md` | archival | 历史文档，不是运行时能力 |

旧资产清单已逐项有 `replaced`/`retired`/`archival` 决策并由测试防止遗漏。当前发布流程
对 linux/amd64 与 linux/arm64 镜像执行版本和资源 smoke，并生成分别带架构镜像 tag 与
node selector 的 Helm 包。历史冻结二进制验收只作为迁移记录，不再进入当前发行物。
