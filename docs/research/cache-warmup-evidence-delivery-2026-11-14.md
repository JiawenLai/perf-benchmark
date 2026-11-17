# 缓存预热成本、目的地路由与覆盖验收

日期：2026-11-14。分支：`codex/cache-warmup-integration`。本报告承接[设计取舍](cache-warmup-design-tradeoffs-2026-11-14.md)和[实施计划](../superpowers/plans/2026-11-14-cache-warmup-evidence.md)。

## 本轮结果

保留完整首轮输入与原输出预算，补齐准备成本和范围证据，增加多目的地推理路由、重复次数、有界并发和总请求上限。多节点部分使用真实 HTTP + 进程内原生 Executor 的状态型 mock 验收。

本轮计划的 5 项任务全部落地并完成检查。合并主干前的全量 Python 回归 **3828 passed**，Executor 语句与分支综合覆盖率 **93.76%**；前端 **469 tests passed**。这些数字对应下方的首轮验证记录，集成交付使用文末的新记录。

“请求成功发送到配置目的地”“请求实际由哪个 rank 执行”“目标 KV 在正式启动时仍驻留”分开表达。
当前生产结果对实际副本及驻留保持 `unverified`；mock 用独立的收到请求、实际 rank 和 LRU 状态作验收 oracle。
真实 vLLM/SGLang、GPU、多节点驻留和性能收益未验收。首轮报告形成时尚未 commit、push 或 merge；后续 Git 交付依据用户的明确授权执行。

## 逐项落地

| 要求 | 落地内容 | 证据 |
| --- | --- | --- |
| 保留完整首轮 | `first_turns` 保留原正文、已有历史、Header、有效参数及输出预算；正式 live 历史只来自正式响应 | 原有 recorded/live/snapshot/Responses E2E 与新增三目的地首轮 E2E |
| 准备成本 | 总耗时、规划/服务预热/缓存预热/清理耗时，缓存请求结束至正式 Trial 启动间隔；取消基线采集也计入总耗时 | app 单测、持久化 HTTP E2E、SQLite/Parquet 对照 |
| 服务 usage | 分别保存服务预热、缓存预热的已知输入/输出 token 小计及各自覆盖请求数；未回报部分保持未知 | 完整、部分、缺失 usage；失败与取消场景；Web/导出展示 |
| 发送范围 | 初始 cycle 0、内容模式、输出策略、共享/显式目的地、重复/并发/总上限与派发顺序 | 启动预览、准备事实和跨 Run 比较 |
| 多 DP 路由 | 独立 `destinations`，每项 name/base_url/replica；同一个 Executor 实例派生目的地 runtime，Trial ID 与 cache salt 不变 | Chat/Completions/Responses 路由测试；三 rank HTTP 实际请求 oracle |
| 请求覆盖 | 每个输入×目的地×重复次数形成有界计划；覆盖只按至少成功一次的输入计数，不以重复数虚增 | 2 输入×3 目的地×2 次=12 次缓存请求，6 个不同覆盖组合 |
| 实际副本与驻留边界 | 目的地、声明副本、观测 targets、实际路由和驻留分开；内部转发、粘性入口、淘汰和缺 rank 不输出全热通过 | 偏斜、转发、容量不足、缺 metrics rank 的反例 |
| 失败与清理 | 首个失败/取消立即阻止新派发，取消并等待同伴释放，再关闭 runtime；保留部分尝试/成功/usage/覆盖 | 延迟 release、native cancelled、并发取消、503、runtime/session 清理回归 |
| 比较与报告 | 目的地声明及规范化 URL 指纹纳入策略；仅改地址也识别差异；耗时/usage 不作为策略相等条件 | 比较测试、console/HTML/shareable、工作台、SQLite/Parquet/API |

两种内容模式与目的地路由是正交选项。`first_turns` 仍适合“选中请求已经完整执行过”的初态；`token_prefix` 仍适合“只有指定原始前缀已经执行”的初态。本轮没有把完整首轮悄悄改成 1-token 输出。

## 固定 mock 结果

下面五组使用相同正式输入：6 条请求，每条 12 个 mock token。精确前缀长 8，块长 4。正式流量始终走原 gateway。命中数由真实收到的 token ID、model、salt、rank 和缓存状态计算。

| 场景 | 配置目的地发送覆盖 | mock 实际输入×rank 覆盖 | 正式 local hit / query |
| --- | --- | --- | --- |
| 三个直接目的地 | 6/6 | 6/6 | 48/72 |
| 共享入口重复三次但粘性路由 | 2/2，共发送 6 次 | 2/6 | 16/72 |
| 三个声明目的地都转发到同一 rank | 6/6 | 2/6 | 16/72 |
| 三个目的地，容量不足导致淘汰 | 6/6 | 曾发送 6/6；不保证启动时驻留 | 0/72 |
| 三个目的地，exporter 漏掉一个 rank | 6/6 | 6/6 | 可见 counters 为 32/48；mock 实际为 48/72 |

最后一组 metrics targets 仍是 2/2，证明“端点能采到数据”不能证明预期 rank 都在数据里。目的地成功也不能证明输入仍驻留。生产事实保留未知，不用 mock 的 oracle 覆盖生产验证字段。

新增 HTTP E2E 同时验证两种内容模式、失败及取消。两次重复、全局并发 2 的测试中，实测 mock handler 峰值为 2；正式结果只有 6 个 Turn/Attempt、72 个输入 token 和 18 个输出 token。缓存准备的独立 usage 分别为精确前缀 96/12、完整首轮 144/36，均未进入正式总量。

## 成本与时序

```mermaid
flowchart TD
    A[计划与协议预检] --> B[模型检查与服务预热]
    B --> C[缓存请求与会话清理]
    C --> D[runtime 与临时正文关闭]
    D --> E[正式 counter baseline]
    E --> F[正式 runtime 初始化]
    F --> G[Trial 启动与正式流量]
```

准备总耗时从应用准备开始到 baseline 完成，覆盖 A–E。缓存阶段耗时覆盖 C；清理耗时覆盖 D。
`formal_start_delay_ms` 从 C 结束到 G 前，包含 D、E、F。它表示正式 Trial 启动边界，不是第一条请求的网络发送时刻。
失败或取消保留已经消耗的成本，未开始的阶段是未知。usage 只取服务回报，输入、输出各自有覆盖分母；部分可观测时展示已知小计及覆盖数量。

所有成本仍只在 preparation metadata 中。正式 TTFT、ITL、TPOT、E2E、吞吐公式和测量分母未更改。没有新增准备期性能指标系统、主动缓存验证探针、SQL 表或并行结果文件。

## 配置与部署边界

本节记录当时的[三目的地完整首轮配置](https://github.com/Loading-Universe/perf-benchmark/blob/c77060e8e3a21c593104201402abaeedbd7ce77c/examples/corpus/cache-warmup-destinations.yaml)。该配置现已移除；当前版本统一使用正式推理服务入口，参见[单入口前缀池示例](../../examples/corpus/cache-warmup-dataset.yaml)与[实验控制文档](../experiments-and-control.md#主动缓存预热)。历史验证结果保持原样。

- 默认共享入口、单次、并发 1；新增 `repeats`、`concurrency`（最多 32）、`request_limit`（默认 10000）。
- 显式 `destinations` 最多 32 项，name、规范化 base_url、声明 replica 分别唯一。每个目的地使用同一协议路径并通过 `/v1/models` 检查；其 URL 与 metrics targets 完全独立。
- `max_requests` 限制不同 token 前缀数；`request_limit` 限制输入数×目的地数×重复次数，均不含原服务预热请求。
- 所有输入、协议和请求总上限在任何 HTTP 前预检。并发发送只创建固定数量的 worker，不按请求数预建 task 或正文队列。
- 结果不保存原始地址；稳定路由指纹用于发现地址变化。它证明配置差异，不证明物理服务身份。

vLLM 官方区分共享内部负载均衡、节点内混合负载均衡和每 rank 独立端点，DP engine 各有独立 KV cache。本实现的显式目的地适合有对应推理端点的部署；若某端点仍在内部转发，客户端成功不能直接证明预期 rank。[vLLM DP 部署文档](https://docs.vllm.ai/en/stable/serving/data_parallel_deployment/)

## 合并主干前的验证记录

最终完整回归通过；下列跳过项与真实环境边界保留，不计为通过。

| 检查 | 已获得的证据 |
| --- | --- |
| `uv lock --check` | 通过，87 包；没有新增依赖 |
| 最终全量 Python + Executor coverage | **3828 passed、63 skipped、2 deselected，726.89 秒；综合覆盖率 93.76%，达到 90% 门槛，没有测试 warning** |
| Executor 路由 | 31 项新测试 RED→GREEN；Executor 独立回归 700 passed |
| app / 原有缓存 E2E / 新路由 E2E | 80 passed，30.94 秒；随后路由指纹与相邻回归 75 passed，10.17 秒 |
| 多节点独立入口 | 10 个固定场景通过，stderr 为空；新增路由 E2E 9 passed |
| 消费者与存储 | 66 项消费者/导出测试与 16 项存储测试通过 |
| 前端 | 469 tests passed，production build 通过 |
| 浏览器 | 8 项桌面/移动场景通过，含实际三目的地 mock Run；无页面错误，移动表格在容器内滚动 |
| 独立审查 | 4 项问题已按 RED→GREEN 修复：失败前置停止派发、单 worker 取消、基线取消成本、URL-only 比较差异 |
| 格式 | 改动 Python 的 Ruff、`git diff --check` 通过 |
| 文档图示 | Mermaid 解析与 Chromium 实际渲染通过，时序图可读 |
| 核心规模 | 11,291 行，较 HEAD +276、较上一轮预热实现 +116；超过 11,000 软限制，未增加排除项或改阈值 |

完整 Python + Executor coverage 曾在补路由指纹时主动中断（1222 passed，39 skipped，2 deselected，295.10 秒），不计为全量通过；记录保留为 `interrupted-pytest.log`，修改后重新执行最终全量。

最终命令为 `HF_HUB_OFFLINE=1 HF_DATASETS_OFFLINE=1 XDG_CACHE_HOME=/tmp/cache-warmup-evidence-validation uv run --no-sync pytest --cov --cov-config=tests/executor/coverage.ini -q --tb=short --show-capture=no --durations=8`，完整日志为 `final-pytest.log`。
跳过项包括显式启用的真实模型服务、外部数据集、Docker 观测栈、性能验收和缺少可选依赖的场景。
本轮没有修改生产 Rust 源码，未将 mock 测试记为 GPU 或真实服务性能验收。

本轮证据位于 `.superpowers/sdd/2026-11-14-cache-warmup-evidence/`：完整日志、独立报告、10 组 SQLite/Parquet、JSONL 验收摘要及桌面/移动截图。它们是本机测试证据，不是新增生产结果格式。没有运行或声称 CI 通过。

## 集成主干后的交付验证

功能提交为 `05f08153`，集成基线为主干 `ccffa7a7`。相对该主干有 58 个缓存预热相关文件，另含下述 1 个主干测试清理顺序修正。保留主干的响应质量采集契约：准备请求不采集响应正文，正式请求继续传递正式采集上下文。

| 检查 | 集成后的证据 |
| --- | --- |
| 依赖锁与格式 | `uv lock --check` 通过，87 包；35 个改动 Python 文件的 Ruff 通过；合并冲突全部解决 |
| 全量 Python 与 Executor coverage | **4109 passed、1 failed、63 skipped、2 deselected，1144.13 秒；综合覆盖率 97.45%，达到主干 95% 门槛，无测试 warning**。唯一失败为下述测试自身的并发回收竞态，不能记作全量通过 |
| 失败定位与修正后验证 | 整个响应质量 worker 文件先复现为 33 passed、1 failed；确定性交错诊断复现后，仅调整测试 teardown 顺序，文件内 34 项与定向诊断共 **35 passed，11.46 秒** |
| 前端完整回归 | 42 个文件、475 项测试通过，82.70 秒；`npm test -- --maxWorkers=1` |
| 前端生产构建 | 通过，包含 TypeScript 检查 |
| 实际 Run 浏览器检查 | 使用当前 SQLite schema 重新生成三目的地 mock Run；桌面 1440、手机 390 检查通过，无页面错误或整体溢出，手机表格在容器内滚动 |
| 独立审查 | 当前暂存补丁相对主干的代码及范围审查通过，无可复现的 P1/P2；两份实施计划分别 26/26、5/5 完成 |
| 核心规模 | 12,927 行；同规则主干为 12,651 行，本次增加 276 行；保留 11,000 软限制与原分类 |

唯一失败 `test_live_process_after_kill_deadline_keeps_spool_owned` 来自主干未改动的测试：测试的 `process.join()` 与 receiver 的晚退出回收并发。定向诊断在外部线程 `waitpid()` 已回收子进程但尚未发布 `returncode` 时阻塞，确认 receiver 会看到未发布状态、跳过 owner 释放并退出，随后原断言失败。修正只让测试先等待 sender/receiver 退出，再做最终 `join()`；保留原故障注入、期限与全部断言，未修改生产代码、公共 fixture 或覆盖率配置。

该修正经独立复审通过，原失败及确定性 RED/GREEN 日志分别保留于 `merge-quality-worker-focused.log`、`merge-quality-reap-red.log`、`merge-quality-reap-green.log`。修正后验证覆盖整个受影响测试文件；没有再次执行全量，也不把先前全量的失败记录改写为全部通过。

首次集成验证与其他本机任务并行时，前端有 3 个等待超时；Python 出现 3 个 TUI 子进程就绪超时后主动中断，记录为 145 passed、3 failed、2 deselected，不计为完整回归。未修改源码或超时门槛，失败前端文件的串行对照 47/47 通过，TUI 文件独立对照 11/11 通过，之后本任务分开执行完整前端与 Python 回归。首次失败日志 `merge-frontend-tests.log`、`merge-pytest.log` 保留，不把这次功能回归当作空闲机器上的性能验收。

集成后的 Python 命令为 `HF_HUB_OFFLINE=1 HF_DATASETS_OFFLINE=1 XDG_CACHE_HOME=/tmp/cache-warmup-evidence-merge-validation uv run --no-sync pytest --cov --cov-config=tests/executor/coverage.ini -q --tb=short --show-capture=no --durations=8`，日志为 `merge-pytest-final.log`。主干的 Executor 综合覆盖率门槛为 95%，未降低门槛。前端和浏览器详情见本机 `merge-consumers-report.md`，新 mock Run 位于 `merge-direct/`；旧 schema 证据保留且未迁移。
