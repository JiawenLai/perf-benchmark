# Old/New Coverage Audit

审计日期：2026-07-18。

结论：当前重构已经覆盖主要压测主线，但**还不能声称完全覆盖旧版功能**。`functional_coverage_matrix.md` 记录的是已迁移新链路的契约，不等价于旧仓库全部入口、参数、脚本和数据集别名的逐项兼容证明。

旧 CLI 的 95 个长参数已经全部分类并由测试冻结，见 [`legacy_cli_matrix.md`](legacy_cli_matrix.md)。参数清单已闭合，但其中包含明确退役和新命令替代项，因此仍不代表逐字节 drop-in compatibility。

旧 dataset registry 的 25 个唯一名称也已闭合：19 个 typed mapping、6 个显式退役，见 [`legacy_dataset_matrix.md`](legacy_dataset_matrix.md)。旧仓库脚本和发行资产的边界见 [`legacy_repository_artifacts.md`](legacy_repository_artifacts.md)。

## 已确认覆盖

- 数据读取、规范化、用户/会话分组、时间排序、磁盘化快照和有界内存准备。
- 全量/首段/随机无放回/分组配额采样及 preserve/历史/随机排序。
- 固定并发、固定 RPS、Poisson/Gamma/确定性到达、历史回放、session workload、think time 和 append-actual context。
- OpenAI chat/completions、embeddings、rerank、audio，以及 MindIE/KTS/Mistral 变体。
- SQLite 结果、指标、分布、单 trial CSV/XLSX/HTML、MySQL outbox 和 post-run sync。
- 旧 dynamic、multi-turn、request-rate、historical replay、per-user replay 的主要 typed translation。

证据来源：`tests/` 全量契约测试、`tests/test_compatibility_verification.py`、`tests/test_dataset_memory.py` 和 `docs/functional_coverage_matrix.md`。

## 真实数据集验证

2026-07-18 使用用户提供的数据集做了实际准备验证（只写 `/tmp` 工作目录，不连接推理服务）：

- `open_qa.jsonl`：3293 条，`mapped-chat/openqa`，3293 normalized、3293 units、0 rejected、0 issues。
- `swe_bench_openai_new_matched_v6`：9600 个 JSON 文件、约 1.9 GB，`directory/openai-messages`，9600 normalized、9600 units、0 rejected、0 issues。
- SWE-Bench 的 prepared DB 约 1.64 GB；在 builder 使用“行数 + serialized bytes”双批量上限后，RSS 峰值约 438 MiB（配置预算 512 MiB）。此前固定 500 行批量会达到约 1.0 GiB，该问题已修复并由真实目录验证。

## 尚未完全覆盖

| 旧版能力 | 当前状态 | 证据 |
|---|---|---|
| `stats` 子命令：数据集 input/output/turns/system 分布和 HTML 报告 | 基础能力已覆盖 | 新 CLI 支持 `--config` 和旧式 `--dataset-path/--dataset-type`，统计服务使用有界 reservoir；输出 input/output/turns/system summary 和 HTML。旧版所有 Plotly 视觉细节未逐项复刻 |
| 固定输入长度/输出长度的 static-style sweep | 基础能力已覆盖 | `SweepConfig.length_pairs` 为每个长度组合建立独立 selection/trial；selection 在磁盘上按精确 token 长度过滤 |
| `stop_strategy=acc` 的 Goodput 派生、跨越点插值和精度搜索 | 基础能力已覆盖 | `application.tuner` 使用单一 `TuningSearch`；ACC policy 支持多指标、最严格跨越点线性插值、已测点 midpoint fallback 和整数容差。legacy SLO/Goodput 会翻译为健康方向的 typed trial criteria |
| 旧 export 的 file/MySQL/SQLite 多 case 对比、`--cases`、`--metrics`、`--metric-stats` | 部分覆盖 | 新 `ReportService` 和 CLI 已支持同一 SQLite 中 `--run-ids A,B` 的 CSV/HTML 对比；旧多源参数仍未全部迁移 |
| `save.metadata`、`case_id`、环境标签和旧报告元数据 | 已覆盖基础 contract | `EffectiveConfig.metadata`、旧 `[save.metadata]` 翻译和 SQLite run manifest 已有单测；旧报告所有字段仍未逐项复刻 |
| `warmup_num` 浮点比例，特别是 per-user warmup | 部分覆盖 + 明确退休 | 全局 `requests/ratio` 已覆盖；per-user 隐式切片会改变 trace，translator 明确拒绝并指向预切分或 first-turn warmup |
| `shakespeare`、`time-replay`、`random-rerank`、`random-audio`、`random-mm` 旧 dataset-type 入口 | 覆盖 + 明确退休 | `time-replay` 已实现；依赖隐式生成/默认文件的其他 alias 明确退休，translator 指向有界数据或 manifest |
| 旧 API flags：`disable_thinking`、`disable_ignore_eos`、`logprobs`、`best_of` 等 | 基础字段已覆盖 | legacy translator 将这些字段保留到 typed target `extra_body`，有翻译单测；服务端对字段的具体语义仍由目标 API 负责，未做服务端行为仿真 |
| 未指定 model/response mode 时从服务自动探测 | 明确退休 | 蓝图禁止配置层连接服务发现；translator 要求显式 model/protocol，避免环境相关的静默选择 |
| PyInstaller、Docker/Helm、数据转换和批量报告脚本 | 未迁移，独立范围 | 属于 deployment/tooling，不计入 runtime 覆盖；在独立迁移完成前不能声称发行包完全替代旧仓库 |

## 明确退休而非兼容

以下两项不是遗漏，而是有意改变并需要迁移配置：

- `dynamic_max_concurrency = inf`：禁止无界 in-flight 状态，改为有限并发/有限 `max_in_flight_requests`。
- `[dataset.synthetic_data]` 和 `[dataset.conversation_generation]` inline synthetic：改用有版本、可缓存、有界的 `synthetic-token` manifest。

## 完成条件

在补齐上表的缺口，或为每一项提供明确的 `retired` 决策、迁移示例和行为测试之前，不能把重构标记为“完全覆盖旧版”。当前更准确的状态是：**核心性能测试链路已覆盖，完整旧版兼容尚未完成**。
