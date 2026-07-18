# Legacy Repository Artifact Scope

本账本用于回答“是否完全替代旧仓库”，不把离线脚本和发行资产混入 benchmark runtime 架构。

| Legacy assets | Status | New owner / decision |
|---|---|---|
| `main.py`, `version.py`, `config_schema.json` | replaced | package CLI、`perf_benchmark.__version__`、`schema` 子命令 |
| `requirements.txt` | replaced | `pyproject.toml` + `uv.lock` |
| `Dockerfile`, `pack.sh`, `model_perf.spec`, `perf-benchmark.spec` | not migrated | deployment/release scope；需要目标运行环境单独验收 |
| `scripts/convert_to_openai_messages.py`, `preprocess_longbench.py`, `zhuge_to_loogle.py` | not migrated | 离线数据转换；runtime 接受转换后的 bounded dataset |
| `scripts/analyze_system_prompt_distribution.py`, `assign_swe_token_names_openai.py`, `desensitize_system_prompt.py`, `fix_missing_tool_parameters.py`, `generate_sznsh_500.py`, `match_swe_bench_distribution.py` | not migrated | 数据治理/修复工具，不进入 Run 主线 |
| `scripts/gen_exports.py`, `gen_formal_report.py`, `gen_report_md.py`, `gen_slo_summary.py` | partial replacement | 新 `export`/comparison/report query 覆盖核心事实；旧版排版和多源工作流未逐项复刻 |
| `scripts/find_comparison_pairs.py`, `gen_sh.py` | not migrated | 批量实验编排，属于独立 orchestration scope |
| `scripts/sqlite_to_mysql.py` | replaced for runtime facts | transactional outbox + explicit post-run MySQL sync；旧任意 SQLite 搬运脚本未保留 |
| `_check_prefix.py`, `_test_imp.py` | retired | ad-hoc diagnostic files，不是产品入口 |
| `diagrams/`, `release*.md` | archival | 历史文档，不是运行时能力 |

因此当前可以声称“蓝图定义的核心 benchmark runtime 与旧主要入口已有覆盖/迁移决策”，但不能声称“旧仓库所有发行物和离线工作流均可 drop-in 替代”。继续把这些脚本复制进新包会增加代码量并破坏模块边界；若确有交付需求，应按 deployment、data tooling、experiment orchestration 三个独立范围立项。
