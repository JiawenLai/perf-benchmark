# Old/New Coverage Audit

审计日期：2026-07-21。

结论：产品运行时只保留 canonical typed config、SQLite facts、run-id 查询和容量搜索；历史迁移矩阵仅作为审计档案，不再提供旧入口。Docker/Helm 和真实推理服务均已完成实际环境验收。

旧 CLI、dataset registry 和发行脚本矩阵仅作为迁移档案保留，不再由产品代码导入或解析。

## 已确认覆盖

- 数据读取、规范化、用户/会话分组、时间排序、磁盘化快照和有界内存准备。
- 全量/首段/随机无放回/分组配额采样及 preserve/历史/随机排序。
- 固定并发、固定 RPS、Poisson/Gamma/确定性到达、历史回放、session workload、think time 和 append-actual context。
- OpenAI chat/completions、embeddings、rerank、audio，以及 MindIE/KTS/Mistral 变体。
- SQLite 结果、指标、分布、单 trial CSV/XLSX/HTML、MySQL outbox 和 post-run sync。空路径创建唯一 canonical schema identity；非空不兼容库在修改前失败，不支持历史结果库原地升级。`logical_requests` 保存逻辑终态，`request_results` 每行保存一个 attempt，`post_process_executions` 追加每次 export/sync；同步将完成 execution 事务性写入 MySQL，并始终保留 canonical 本地 SQLite。HTML 保持有界查询；ITL 按 attempt 保存一个列表，原始 token offsets 不作为新结果持久化；trial 完成后由 `metric_samples` 生成带版本的 `metric_points`。
- fixed-concurrency、request-rate、historical-replay、fixed-active-sessions 和 session-request-rate 的 canonical workload。

证据来源：`tests/` 全量契约测试、
`tests/test_client_overhead.py`、`tests/test_dataset_memory.py` 和
`bluemap/functional_coverage_matrix.md`。其中 2026-07-20 真实运行的
100k/1m/2m 阶梯 RSS 为 45.14/45.25/45.42 MiB，单用户 200 万条外存分组门禁
同时通过。旧版 `ModelBenchmark` 在同一 Python/主机上的 10/100 请求客户端开销
已保存为离线 fixture；新版用 7 轮中位数门禁 p95 dispatch 与 CPU/request。
OpenAI chat 的 text/reasoning/tool-call/usage/embedded-error SSE 和 non-stream JSON
也已保存为脱敏 fixture；fake server 另行覆盖 4xx、5xx、timeout 和 cancellation。
2026-07-24 当前非 E2E 全量套件为 484 passed；另有 1 个需
`PERF_RUN_LARGE_DATA_TESTS=1` 显式开启的大数据门禁和 1 个需
`PERF_RUN_MYSQL_TESTS=1` 的真实 MySQL 集成门禁，默认运行时分别 skip。Ruff check、
compileall、lock check、diff check 和 AST 代码量门禁同时通过。MySQL 8.4 隔离容器实测
1 passed，证明本地/远端 execution ID 一致且凭据不进入 config；已部署的 Ollama
`qwen3.5:0.8b` 实测 1 个 Logical Request、1 个 Attempt、HTTP 200、success 和 metric
points 均持久化，Run manifest 同时记录 `fixed-concurrency` 与 `always-admit`。
另一次 Ollama + MySQL 组合 smoke 使用 `save_local=false`：MySQL 中 Run 与同一
Post-process Execution 均为 completed 后，本次 Run 的本地临时 SQLite 才被删除。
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
| `stats` 子命令：数据集 input/output/turns/system 分布和 HTML 报告 | 基础能力已覆盖 | 新 CLI 支持 typed `--config` 或 standalone `--dataset-path/--dataset-adapter`，统计服务使用有界 reservoir；输出 input/output/turns/system summary 和 HTML |
| 固定输入长度/输出长度的 static-style sweep | 基础能力已覆盖 | `SweepConfig.length_pairs` 为每个长度组合建立独立 selection/trial；selection 在磁盘上按精确 token 长度过滤 |
| 容量边界搜索、Goodput 和多条件判定 | 基础能力已覆盖 | `CapacitySearch` 支持 `binary`/`interpolated`，`quality.sweep_guard` 与 `quality.capacity` 独立，阈值容差、ALL/ANY 和方向感知分位数统一由 results/application 实现 |
| run-id 导出的 CSV/XLSX/HTML 对比 | 基础能力已覆盖 | 所有 exporter 直接查询 canonical SQLite run/trial/request facts；`--run-id/--run-ids` 是唯一入口，HTML 可重复导出且不依赖历史 case 表 |
| metadata、环境标签和运行快照 | 已覆盖 | `EffectiveConfig.metadata` 和 SQLite run manifest 持久化；`run_id` 只能由系统生成，不接受配置或 metadata 注入 |
| `warmup_num` 浮点比例，特别是 per-user warmup | 部分覆盖 + 明确退休 | 全局 `requests/ratio` 已覆盖；per-user 隐式切片会改变 trace，translator 明确拒绝并指向预切分或 first-turn warmup |
| `shakespeare`、`random-rerank`、`random-audio`、`random-mm` 旧 dataset-type 入口 | 已覆盖 | synthetic/random aliases 在 Run 前冻结为内容寻址的有界 manifest，并复用流式 token/asset reader |
| `time-replay` 旧 dataset-type | 明确退休 | chat/completion 分别迁移为 `openai-messages`/`openai-completions`；回放由 workload/selector/orderer 表达 |
| 非 canonical 旧 API flags | 明确退休 | 新 CLI 不再解析旧扁平参数；需要的服务端扩展直接写入 typed `target.extra_body` |
| 未指定 model/response mode 时从服务自动探测 | 明确退休 | 蓝图禁止配置层连接服务发现；translator 要求显式 model/protocol，避免环境相关的静默选择 |
| Docker/Helm 双架构交付 | 已迁移，历史环境验收完成 | 0.4.0 起只发布 linux/amd64（x86_64）与 linux/arm64（aarch64）镜像归档；构建后校验 image metadata、跨架构 CLI、内置 tokenizer/数据集/`docs/examples`。两套 Helm 包分别默认使用 `0.4.0-amd64`/`0.4.0-arm64` tag，并设置对应 `kubernetes.io/arch` selector。历史 PyInstaller 冻结包验收保留为审计记录，但冻结包已退休，不再作为当前交付物。Helm 的 non-root initContainer、PVC 和资源约束继续保留。 |
| 真实推理服务端到端 smoke | 已完成 | 2026-07-21 使用 `http://127.0.0.1:11434/v1/chat/completions` 和 `qwen3.5:0.8b` 实测。OpenQA 非流式 Run 从 3293-unit cache 中选择 2 条，2/2 success，持久化独立 scheduled/started、TTFT/E2E/TPOT 和 usage；SWE-Bench 目录中 3 条同用户记录构成 1 个 conversation unit，以 zero think-time 做部署 smoke，流式 3/3 success、3 个 distinct attempt/turn、`turns_started=turns_completed=3`，并持久化 ITL/decode/session-duration、SessionCompleted 和正常 drain。历史 arrival-gap 路径另有 typed fake-clock 契约测试，smoke 不等待生产时间间隔 |
| 数据转换和批量报告脚本 | 已覆盖 | `normalize`、LongBench/Zhuge 转换、system-prompt 分布/匹配、XLSX 重采样、`run-plan`、`discover-comparisons` 和 `sync-remote` 均有外存/流式实现与契约测试；不恢复携带环境凭据的 shell 生成 |

## 明确退休而非兼容

以下两项不是遗漏，而是有意改变并需要迁移配置：

- `dynamic_max_concurrency = inf`：禁止无界 in-flight 状态，改为有限并发/有限 `max_in_flight_requests`。
- synthetic 数据会在 Run 前冻结为有版本、可缓存、有界的 `synthetic-token` manifest。

## 完成条件

功能迁移账本、Docker image build/smoke、Helm install/upgrade 和 OpenQA/per-user 真实推理服务 smoke 均已闭合。已明确退役的无界或隐式语义是迁移决策，不属于待补的兼容缺口。
