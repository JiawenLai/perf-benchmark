# Old/New Coverage Audit

审计日期：2026-07-21。

结论：旧仓库的 runtime、CLI、dataset registry、离线脚本和发行资产已有逐项迁移决策与自动门禁。这不是逐字节 drop-in 兼容声明：蓝图明确退役的无界或隐式行为不会恢复；Docker/Helm 和真实推理服务均已完成实际环境验收。

旧 CLI 的 95 个长参数已经全部分类并由测试冻结，见 [`legacy_cli_matrix.md`](legacy_cli_matrix.md)。参数清单已闭合，但其中包含明确退役和新命令替代项，因此仍不代表逐字节 drop-in compatibility。

旧 dataset registry 的 25 个唯一名称也已闭合：19 个 typed mapping、6 个显式退役，见 [`legacy_dataset_matrix.md`](legacy_dataset_matrix.md)。旧仓库脚本和发行资产的边界见 [`legacy_repository_artifacts.md`](legacy_repository_artifacts.md)。

## 已确认覆盖

- 数据读取、规范化、用户/会话分组、时间排序、磁盘化快照和有界内存准备。
- 全量/首段/随机无放回/分组配额采样及 preserve/历史/随机排序。
- 固定并发、固定 RPS、Poisson/Gamma/确定性到达、历史回放、session workload、think time 和 append-actual context。
- OpenAI chat/completions、embeddings、rerank、audio，以及 MindIE/KTS/Mistral 变体。
- SQLite 结果、指标、分布、单 trial CSV/XLSX/HTML、MySQL outbox 和 post-run sync。SQLite 当前为 schema version 8，HTML 保留有界查询并恢复旧版环境/metadata 信息展示；ITL 按 request 保存一个列表，不再按 token 写多行，原始 token offsets 不作为新结果持久化。
- 旧 dynamic、multi-turn、request-rate、historical replay、per-user replay 的主要 typed translation。

证据来源：`tests/` 全量契约测试、`tests/test_compatibility_verification.py`、
`tests/test_client_overhead.py`、`tests/test_dataset_memory.py` 和
`docs/functional_coverage_matrix.md`。其中 2026-07-20 真实运行的
100k/1m/2m 阶梯 RSS 为 45.14/45.25/45.42 MiB，单用户 200 万条外存分组门禁
同时通过。旧版 `ModelBenchmark` 在同一 Python/主机上的 10/100 请求客户端开销
已保存为离线 fixture；新版用 7 轮中位数门禁 p95 dispatch 与 CPU/request。
OpenAI chat 的 text/reasoning/tool-call/usage/embedded-error SSE 和 non-stream JSON
也已保存为脱敏 fixture；fake server 另行覆盖 4xx、5xx、timeout 和 cancellation。
当前全量套件为 449 passed、1 个需 `PERF_RUN_LARGE_DATA_TESTS=1` 显式开启的
大数据门禁 skip；Ruff format/check、compileall、lock check、diff check 和 AST
代码量门禁同时通过。
旧仓库在同一环境执行为 215 passed、49 skipped；新版的兼容矩阵和 old/new
fixture 对照在此基础上覆盖已迁移能力，skip 主要是旧版真实服务/环境场景。

## 真实数据集验证

2026-07-18 使用用户提供的数据集做了实际准备验证（只写 `/tmp` 工作目录，不连接推理服务）：

- `open_qa.jsonl`：3293 条，`mapped-chat/openqa`，3293 normalized、3293 units、0 rejected、0 issues。
- `swe_bench_openai_new_matched_v6`：9600 个 JSON 文件、约 1.9 GB，`directory/openai-messages`，9600 normalized、9600 units、0 rejected、0 issues。
- SWE-Bench 的 prepared DB 约 1.64 GB；在 builder 使用“行数 + serialized bytes”双批量上限后，RSS 峰值约 438 MiB（配置预算 512 MiB）。此前固定 500 行批量会达到约 1.0 GiB，该问题已修复并由真实目录验证。

## 覆盖结论与环境验收

| 旧版能力 | 当前状态 | 证据 |
|---|---|---|
| `stats` 子命令：数据集 input/output/turns/system 分布和 HTML 报告 | 基础能力已覆盖 | 新 CLI 支持 `--config` 和旧式 `--dataset-path/--dataset-type`，统计服务使用有界 reservoir；输出 input/output/turns/system summary 和 HTML。旧版所有 Plotly 视觉细节未逐项复刻 |
| 固定输入长度/输出长度的 static-style sweep | 基础能力已覆盖 | `SweepConfig.length_pairs` 为每个长度组合建立独立 selection/trial；selection 在磁盘上按精确 token 长度过滤 |
| `stop_strategy=acc` 的 Goodput 派生、跨越点插值和精度搜索 | 基础能力已覆盖 | `application.tuner` 使用单一 `TuningSearch`；ACC policy 支持多指标、最严格跨越点线性插值、已测点 midpoint fallback 和整数容差。legacy SLO/Goodput 会翻译为健康方向的 typed trial criteria |
| 旧 export 的 file/MySQL/SQLite 多 case 对比、`--cases`、`--metrics`、`--metric-stats` | 基础能力已覆盖 | CSV 逐行、XLSX read-only、SQLite/MySQL 分批导入临时 canonical 库；case/focus、question-label/run-tag、指标统计量/方向、相对变化、SLO 最大并发及同次 CSV/XLSX/HTML 输出均有契约测试。旧 Plotly 排版和 `.xls` 二进制格式未复刻 |
| `save.metadata`、`case_id`、环境标签和旧报告元数据 | 已覆盖 | `EffectiveConfig.metadata`、旧 `[save.metadata]` 翻译和 SQLite run manifest 已有单测；HTML 独立元信息表展示常用旧字段和自定义字段，长字段可悬停查看 |
| `warmup_num` 浮点比例，特别是 per-user warmup | 部分覆盖 + 明确退休 | 全局 `requests/ratio` 已覆盖；per-user 隐式切片会改变 trace，translator 明确拒绝并指向预切分或 first-turn warmup |
| `shakespeare`、`time-replay`、`random-rerank`、`random-audio`、`random-mm` 旧 dataset-type 入口 | 已覆盖 | `time-replay` 使用专用 normalizer；synthetic/random aliases 在 Run 前冻结为内容寻址的有界 manifest，并复用流式 token/asset reader |
| 旧 API flags：`disable_thinking`、`disable_ignore_eos`、`logprobs`、`best_of` 等 | 基础字段已覆盖 | legacy translator 将这些字段保留到 typed target `extra_body`，有翻译单测；服务端对字段的具体语义仍由目标 API 负责，未做服务端行为仿真 |
| 未指定 model/response mode 时从服务自动探测 | 明确退休 | 蓝图禁止配置层连接服务发现；translator 要求显式 model/protocol，避免环境相关的静默选择 |
| PyInstaller、Docker/Helm | 已迁移，环境验收完成 | package-native 冻结包（134,963,495 bytes，SHA-256 `93e52da376ece4441613cefce6672e6e64f2b2b7d0d6bbd05cd6bb6aa069c84b`）通过版本、14 个子命令 help 与 schema 2.0 smoke；Docker/Colima 构建 `perf-benchmark:acceptance-0.3.2`（image `712ea8cfa071`，643,952,449 bytes），非 root、可写数据卷、可选依赖和 CLI/schema smoke 均通过；离线单样本容器 fixture 还完整执行 dataset/application/SQLite 主线，对明确不可达的 loopback 目标返回稳定退出码 4，并持久化 completed Run/Trial 与 `client_error` request；Helm v4.2.3 在隔离 k3d/K3s v1.31.5 集群完成 chart 0.2.0 install 与 0.2.1 upgrade，revision 2 deployed、PVC 保持同一 volume、Pod 内版本/help/schema 通过。真实安装发现 PVC 会遮蔽镜像目录，0.2.1 以同镜像 non-root initContainer 创建 `/data/output` 和 `/data/logs`，并由发行资产测试固定 |
| 真实推理服务端到端 smoke | 已完成 | 2026-07-21 使用 `http://127.0.0.1:11434/v1/chat/completions` 和 `qwen3.5:0.8b` 实测。OpenQA 非流式 Run 从 3293-unit cache 中选择 2 条，2/2 success，持久化独立 scheduled/started、TTFT/E2E/TPOT 和 usage；SWE-Bench 目录中 3 条同用户记录构成 1 个 conversation unit，以 zero think-time 做部署 smoke，流式 3/3 success、3 个 distinct attempt/turn、`turns_started=turns_completed=3`，并持久化 ITL/decode/session-duration、SessionCompleted 和正常 drain。历史 arrival-gap 路径另有 typed fake-clock 契约测试，smoke 不等待生产时间间隔 |
| 数据转换和批量报告脚本 | 已覆盖 | `normalize`、LongBench/Zhuge 转换、system-prompt 分布/匹配、XLSX 重采样、`run-plan`、`discover-comparisons` 和 `sync-mysql` 均有外存/流式实现与契约测试；不恢复携带环境凭据的 shell 生成 |

## 明确退休而非兼容

以下两项不是遗漏，而是有意改变并需要迁移配置：

- `dynamic_max_concurrency = inf`：禁止无界 in-flight 状态，改为有限并发/有限 `max_in_flight_requests`。
- `[dataset.synthetic_data]` 和 `[dataset.conversation_generation]` inline synthetic 会在 legacy adapter 中冻结为有版本、可缓存、有界的 `synthetic-token` manifest。

## 完成条件

功能迁移账本、Docker image build/smoke、Helm install/upgrade 和 OpenQA/per-user 真实推理服务 smoke 均已闭合。已明确退役的无界或隐式语义是迁移决策，不属于待补的兼容缺口。
