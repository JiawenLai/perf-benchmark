# Cache warmup 实现与验收

日期：2026-11-13。分支：`codex/cache-warmup-integration`。基线：`a4e2cb6b9329aca522c6a5126f046ff826ff840d`。

本报告记录首次实现。2026-11-14 后续增加的准备成本、重复/并发与独立目的地能力及其最终检查见[更新验收报告](../../research/cache-warmup-evidence-delivery-2026-11-14.md)。

已按[实施计划](2026-11-13-cache-warmup-integration.md)完成五项开发任务、全部 26 项检查和独立代码复查；最终全量回归通过，3769 passed，Executor 覆盖率 93.72%。当前改动未 commit、push 或 merge。

## 逐项落地检查

| 计划 | 实现与边界 | 验证依据 |
|---|---|---|
| 1. 显式缓存域 | `AttemptInput.cache_domain` 默认 formal；原服务预热显式 service_warmup。正式首个 cycle 与缓存预热同域，Trial、cycle、graph 隔离与 retry 身份保留；metadata.warmup 不再决定缓存域 | `tests/executor/test_cache_salt.py`、`test_cache_marker.py`，既有 AgentX replay/warmup 回归 |
| 2. 完整首轮 | 新增 `app/cache_warmup.py`，从选择后的初始输入取前 N 个 Session 的首个 Turn；保留原正文、预算、协议参数和每记录 Header。预检复用 Executor 准备与释放，在任何 HTTP 前完成；正式 live 历史独立 | app 配置/范围/预检测试；E2E recorded/live/snapshot、Responses、工具/多模态/Header、AgentX timeline |
| 3. 精确 token 前缀 | Completions 专属变换，单 Turn、纯整数 prompt、严格 K 范围；按实际 ID 前缀去重、请求上限 M、临时 BlobStore、输出预算 1；正式输入不变 | 实际 HTTP 收到的 ID 与输出预算 oracle；旧 Parquet 经过 Selector 过滤、重排、limit 后去重；非法参数与取消测试 |
| 4. 事实和消费者 | `PreparationFact.cache_warmup` 保留来源、范围、计划/尝试/成功数量与失败状态；通过既有 metadata 进入 SQLite/Parquet。比较条件、启动预览、工作台、console/HTML/shareable 同步展示；后端验证保持 unverified | 跨 Run 比较、ResultReader/封存、导出、前端测试与桌面/移动浏览器检查 |
| 5. 多节点 mock | gateway + 两个 exporter + 三个 rank，实际 `(model, salt, rank, token prefix)` 驱动 4-token LRU 缓存；支持故障、路由偏斜、窗口外部流量与淘汰 | `benchmarks/cache_warmup_mock.py` 独立五场景；`tests/e2e/test_cache_warmup_integration.py` 23 个新用例，连同相邻回归 34 项通过 |

## 场景和现有数据集

| 场景 | 本次结果 |
|---|---|
| 普通单 Turn / Completions 原始 token-ID | 完整首轮可用；符合严格输入约束时也可选精确 token 前缀 |
| ShareGPT recorded / live 多 Turn | 只预热首 Turn；正式后续 live 请求只使用正式回答。预热回答不会注入正式历史 |
| 已选择、排序后的 Chat snapshot | 按选择后的首 Turn 执行，保留其原有 system、历史、tools 和媒体输入 |
| Stateless Responses | 保留 instructions、tools、input 和原输出预算，不强行覆盖为 1 token |
| AgentX 非 causal timeline snapshot | 通过实际 Parquet、Normalization 与 trace-timeline Scheduler 完成预热和正式执行 |
| AgentX graph / causal、trace-causal | 新缓存预热明确在 HTTP 前拒绝；已有 AgentX 内部 warmup 不变 |
| Embedding / Rerank | 新模式拒绝，原有服务准备能力保留 |
| cycle / repetition / retry | 每 Trial 重做准备；只声称初始 cycle 0，后续 cycle 新域；retry 保留正式域 |
| 已有 generated/tokenize-prompt Parquet | 无需新增字段或重新生成。K 由用户显式指定，不把历史 manifest/hash 直接当作真实可发送前缀 |

完整首轮复用现有数据格式与 Executor 能力，不代表每种外部数据集都完成了真实服务下载和验收。多模态验证证明正文和 Header 保留，未证明真实媒体处理或视觉 token 边界。通用 Chat prefix-only、未来 Turn 预填充、循环补热和逐 rank 定向路由不在本次范围。

## 测量和失败边界

- 顺序为：初始计划与协议预检 → 服务预热 → 主动缓存预热 → 关闭准备 runtime → 正式 counter baseline → 正式执行。默认服务入口和显式多目标入口均有真实 HTTP 时序验证。
- 两种准备请求不进入普通正式 Attempt/Turn、token 数和吞吐窗口。Run 总耗时仍包含准备。TTFT、ITL、TPOT、E2E 和正式统计分母未修改。
- 失败、超时或取消保留已知的计划、尝试与成功数量；准备失败不开始正式流量。延迟 release settlement、session/runtime close 故障保留原始失败，单独记录安全的清理阶段。
- 独立复查复现并修复了直接取消在途 Rust 请求被误记 failed 的竞态；同一真实 Rust 复现现在返回 cancelled。异常链中的私有清理信息也已隔离。
- 观测 target 覆盖不等于每个 prefix 在每个 rank 驻留。端点 503、counter reset、series 变化时，聚合 unavailable，健康目标证据仍保留。

## 验证记录

| 检查 | 结果 |
|---|---|
| `uv lock --check` | 通过，87 个包；未增加依赖 |
| 首次全量 Python + Executor coverage | 3749 passed、63 skipped、2 deselected；1 个具体插件导入边界失败，已修复，未放宽测试；覆盖率 93.72% |
| 最终全量 Python + Executor coverage | **3769 passed、63 skipped、2 deselected，624.84 秒；语句与分支综合覆盖率 93.72%，达到 90% 门槛，无测试 warning** |
| 准备流程定向测试 | 35 passed，包含预检、取消、清理、范围拒绝和脱敏 |
| 新旧缓存预热 E2E | 34 passed；最后两项夹具调整另有 2 passed 复验 |
| 前端 | 468 tests passed；production build 通过 |
| 浏览器 | Chromium 桌面 1440×1000、移动 390×844，各检查完成/失败/无目标观测/部分目标失败；展开和收起可用，无页面横向溢出，宽表在容器内滚动 |
| 架构与规模 | 插件导入边界通过；核心 11,175 行，较基线 +160，超过 11,000 软限制。新增在线计划模块按核心计数，未增加排除项 |
| 格式 | 改动 Python 的 Ruff 与 `git diff --check` 通过 |

首次全量回归中的导出 helper 已迁至既有只读投影模块 `app/results/projections.py`，具体 Exporter 不互相依赖。未修改生产 Rust 源码或原生生命周期实现，执行器 Python 执行链按仓库指定配置做覆盖率验收。

最终命令为 `HF_HUB_OFFLINE=1 HF_DATASETS_OFFLINE=1 uv run --no-sync pytest --cov --cov-config=tests/executor/coverage.ini -q --tb=short --show-capture=no --durations=8`，使用新的临时 XDG cache。跳过项包括显式启用的真实服务、外部数据集、性能验收及缺少可选依赖的场景；不会把它们记为通过。本次没有运行或声称 CI 通过。

一次固定本机准备规模探测使用 8,192 个 Session，每条 768 个 ID，K=512，去重为 128 个请求：构造耗时 0.650 秒，270 个 event-loop heartbeat 样本，最大间隔 5.156 ms；进程 high-water RSS 从 95,223,808 增至 96,468,992 字节。它仅是本机计划构造诊断，无对照组，不构成性能回归或服务性能验收。

完整测试日志、三个分工报告、准备规模探测脚本和浏览器截图保存在工作区 `.superpowers/sdd/2026-11-13-cache-warmup-integration/`，不作为正式 Run 结果格式。

## 多节点 mock 结论

| 固定 mock 场景 | 正式窗口本地 cache 命中 |
|---|---|
| 仅服务预热 | 8 / 48 token |
| 加入精确 token 前缀预热 | 24 / 48 token |
| 请求路由至未热 rank | 该请求本地命中 0 |
| 某目标 503 / reset / series 变化 | 聚合不可用，保留故障和健康目标明细 |

这些数字来自测试缓存状态，并非预设返回值；只用于证明客户端语义、时序和故障处理。**真实 vLLM/SGLang 服务、GPU、多节点 KV 驻留、路由覆盖、吞吐与延迟收益尚未验收。** 当前交付按用户要求以 mock 完成多节点部分。

## 使用入口

- 完整首轮：`examples/corpus/cache-warmup-first-turns.yaml`。
- 原始 ID 前缀：`examples/corpus/cache-warmup-token-prefix.yaml`。
- 仅服务预热的冷组与串行对照：`cache-warmup-cold.yaml`、`cache-warmup-experiment.yaml`。

示例已经过生产配置解析和本机 mock 执行。完整首轮示例完成 2 个准备请求和 2 个正式 Turn；冷暖实验各完成 100 个正式 Turn，暖组预热 4 个不同前缀。真实运行需配置实际服务、模型及 tokenizer 路径。

2026-11-14 补充了[与原始 AISBench 及修改前版本的差分验证](../../research/cache-warmup-equivalence-2026-11-14.md)。关闭新功能的七组已测行为一致；与 AISBench 的精确前缀仅在输入与路由等条件对齐时具有相同的 mock 命中计数，完整首轮和多 DP 策略存在已复现差异。
