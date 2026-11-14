# Cache warmup 成本与目的地覆盖实施计划

> **For agentic workers:** Use executing-plans / test-driven-development task by task. 不 commit 或 push。

**Goal:** 保留完整首轮语义，补齐准备成本与发送范围，再完成多 DP 推理路由及 mock 覆盖验收。

**Architecture:** preparation 组织有界准备任务，Executor 负责目的地 URL，始终复用同一插件的缓存身份。准备事实只作为结果 metadata，不进入正式请求指标。目的地发送成功、实际 rank 和 KV 驻留是不同证据。

**Tech Stack:** 现有 Python asyncio、Rust HTTP Host、SQLite/Parquet、React；不增加依赖。

**Spec:** [已获授权的取舍与建议](../../research/cache-warmup-design-tradeoffs-2026-11-14.md)，第 6、7 节。用户要求按建议实施；完整首轮最小输出策略仍是后续可选项。

## 约束与实现选择

- `first_turns` 保留正文、历史、有效输出预算和 Header；`token_prefix` 保留原始 ID 严格语义。
- 新增 `repeats`（默认 1）、`concurrency`（默认 1，最多 32）、`request_limit`（默认 10000）以及可选 `destinations: [{name, base_url, replica}]`。每个输入按 repetition → input → destination 顺序派发；并发完成顺序不作保证。
- 没有 destinations 时使用原共享入口。显式目的地与 metrics targets 完全独立；replica 仅是用户声明的拓扑身份。记录逐目的地成功请求和至少成功一次的输入数，**不把客户端目的地成功认定为实际 rank 或驻留已验证**。
- 使用同一个 Executor 实例创建目的地 runtime；逻辑 Trial ID 和 salt 不变。所有协议与总请求上限在 HTTP 前预检。故障停止新派发、取消并等待在途请求与资源释放，保留部分事实。
- 准备成本记录总耗时、规划/服务预热/缓存预热/清理耗时、服务 usage 的已知部分及覆盖分母。缺失保留 unknown/partial。缓存准备完成至正式 Trial 启动的间隔包含清理、counter baseline 和正式 runtime 初始化。
- 后端驻留和实际 rank 无可靠只读证据时保持 `unverified`；mock 通过实际收到的目的地与缓存状态独立验收，不能冒充真实集群验收。
- 不改变正式公式、窗口、SQL schema；不增加准备期 TTFT/吞吐系统、主动验证探针或持久索引。

## Tasks

- [x] 1. Executor typed destination：非法 URL 拒绝；三协议目的地改变但同盐；默认 wire 不变。
- [x] 2. 准备成本与有界计划：配置拒绝、总上限、部分 usage、阶段耗时、失败/取消清理、逐目的地输入覆盖。
- [x] 3. 结果消费者：比较条件、预览、Web、console/HTML/shareable、SQLite/Parquet 同源展示；成本不作为策略差异。
- [x] 4. 多节点 mock：每输入×目的地成功、粘性 gateway、错误声明/重复目的地、不可达目标、并发上限、容量淘汰、缺 usage、正式 baseline 时序。
- [x] 5. 文档示例与独立审查：逐项检查，`uv lock --check`、全量 pytest + Executor coverage >=90%、前端测试/build 与桌面/移动检查；真实集群仍未验收。

最终：3828 passed、63 skipped、2 deselected；Executor coverage 93.76%，无测试 warning。前端 469 tests/build、8 个浏览器场景及 10 组独立 mock 通过。完整证据见[交付报告](../../research/cache-warmup-evidence-delivery-2026-11-14.md)。

## Review Focus

失败时部分 usage 是否被误报为完整；重复输入是否误增覆盖；并发取消是否泄漏正文/runtime；路由是否改变缓存域；目的地声明是否被误报为实际 rank/全热；准备耗时是否进入正式窗口。
