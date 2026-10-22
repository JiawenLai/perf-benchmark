# 爬坡持续施压：实施与验证记录

日期：2026-10-22。设计基线为 `d43f7485`；最终验证时工作区 HEAD 为 `39a48f14`。以下为提交前验收快照；当时未执行 commit、push 或暂存。原有 `AGENTS.md` 修改保留。

原始测试报告、截图、数据库与封存文件仅保留在本地 `debug/`、`examples/debug/`，不随文档提交；下文的本地路径不是仓库附件。

四种普通 Scheduler 已统一支持 **爬坡 → 保持 → 排空**，并贯通正式统计、SQLite/Parquet、Console、HTML 与 Workbench。本机功能验证及一次延迟校准通过；真实模型服务与固定目标机版本对照仍未验收。

后续全面 review 及修复见[复查记录](ramp-hold-review-2026-10-22.md)。本文测试数字保留为首次实施验收快照，最终状态以复查记录为准。

## 交付范围

| 阶段 | 已实现内容 | 验证边界 |
| --- | --- | --- |
| M1 | turn-closed-loop 动态 Attempt 许可；冻结 load 计划、真实调度起点、终态事实；精确 hold；可靠写入及 Reader/Console | 先完成最小链路，再扩展其他模式；短请求补位不会提前补满最终并发 |
| M2 | 四模式共用时钟、准入和收尾；开环积分曲线；Poisson/Gamma；repetition、扫描、容量搜索与 GuideLLM 统一 load | 受控时钟与 mock SessionRunner 测试；四模式真实 HTTP Mock 集成 |
| M3 | 运行中可靠 t0；目标/实际压力曲线；overall/hold 并列；跨界计数；SQLite 与 Parquet 同源；文档及可执行示例 | Workbench 与离线 HTML 浏览器检查；新旧存储版本明确拒绝；最终结果独立读取 |
| M4 | 完整回归、增量回归、前端构建/测试、静态检查、一次 C1/C1000 校准 | 本机检查通过；真实模型 E2E、固定目标机改动前后 CPU/RSS/尾延迟对照未验收 |

没有新增依赖。复用 asyncio、DuckDB、PyArrow、NumPy 和已有展示组件。按 TypeSafe 的判断边界，本次时钟、并发许可、统计分母、SLO 和停止逻辑全部确定性实现；没有向测量链引入智能判断或外部 AI 调用。

## 使用方式与行为变化

完整配置见 [examples/ramp-hold.yaml](../examples/ramp-hold.yaml)，现行语义见[持续施压指南](steady-state-pressure.md)。Scheduler 的核心设置为：

```yaml
plugin: turn-closed-loop
settings:
  max_concurrency: 64
  load:
    ramp_up_s: 60
    hold_s: 300
  on_exhausted: cycle
```

- 闭环从 1 个活动 Attempt 许可增长到 C：`1 + floor((C-1) × elapsed / D)`。释放已完成请求的许可只补回当前容量，不提前开放最终 C。Session 闭环的活动 Session 上限保持独立。
- 开环从零到目标率，用累计强度的逆函数生成绝对目标时间；constant、Poisson、Gamma 共用积分路径。Session 开环的 Session 和 Request 时钟各自增长到目标。
- 精确保持窗口为 `t0+D, t0+D+H)`，不等待达到占用阈值才开始，不因占用下降重置或延长。D=0 直接进入保持。
- load 与 stop 互斥，必须明确耗尽策略。Trace 回放拒绝 load。
- 截止后停止产生新 offer；已 offered 的 Attempt 继续准入和排空，可能在 drain 中真正发送请求，相关事实及 deferred admission 保留。
- 尚未执行的 Turn 保持 pending，不伪造失败记录。正常到期可能留下 cancelled Session/Run；`execution_status=succeeded`、`load_completed=true` 与 Run 的领域终态分别保存。
- 配置 load 后，容量搜索的 SLO 与资格判断使用 hold。GuideLLM 各步骤使用同一 load，按 hold 的正式吞吐插值；未配置 load 的固定负载仍使用整体结果。

已删除 `scheduler.plateau`、`arrival_ramp`、旧倍率 ramp 字段及 GuideLLM 独立 `rampup_duration`/startup 调度路径，没有兼容入口、migration 或运行时 fallback。历史调研明确标为实施前快照。

SQLite schema 为 **21**，measurement/formula contract 为 **standard-window-v12**。旧版本结果直接拒绝读取。

## 事实与统计

`LoadStartedFact` 在公共调度真正启动时产生一次，经现有 Metrics → Saver 可靠队列保存；Trial 收尾校验它与 `offering_started_ns` 一致。展示不使用 Trial 创建时间代替调度起点。

hold 与 `steady_occupancy` 是独立窗口。后者仍表示原来的占用条件，不用来替代计划保持期。未配置、未开始或保持不完整时，hold 保存明确 unavailable 原因；较长 drain 不能补成完整 hold。

新增 `offered_rps`、`admitted_rps`、`completed_rps`，按最终 Turn 对应事件在窗口内的计数除以精确窗口时长计算。已观测响应完成速率计入有 `response_completed_ns` 的失败与取消；缺少该时间的领域终态不计入，不用 Turn 清理时间补造响应完成时间。原 `workload_rps` 仍为成功完成吞吐。所有 Attempt 的重试事实与计数继续单独保留。

新增首输出前、输出后在途数量的时间加权统计。它们包含客户端可见的排队和网络阶段，不代表 GPU 的真实 prefill/decode；有效计时缺失或不合法时标为 unavailable，不补零掩盖缺失。失败/取消请求已有的有效阶段计时也进入占用统计。

每个窗口保留带入完成、带出完成和延后准入计数。延迟、吞吐及 SLO 沿用各自明确的样本集合和分母，不从成功请求筛选出一条看似平滑的压力曲线。

Workbench 使用已提交事实，固定 10 秒桶可回填；短测试保留与 t0 重叠的桶。曲线不用于重算正式 hold 或总体 P99。Session 到达目标与请求到达目标分轴展示；actual_session_rate 保留既有相邻到达间隔公式，样本不足明确不可用。

## 验证结果

| 检查 | 结果 | 留档 |
| --- | --- | --- |
| 依赖锁检查 | `uv lock --check` 通过，81 个包 | 未改变依赖 |
| 完整后端回归 | **2,542 passed，50 skipped，2 deselected**，541.47 秒 | [完整 JUnit（本地 `debug/ramp-hold-full-regression.xml`） |
| 展示收尾后的增量组件回归 | **68 passed**，覆盖 GuideLLM、Session timeline 回填、阶段占用和 HTML | 组件 JUnit（本地 `debug/ramp-hold-final-components.xml`） |
| 指标/结果服务及集成回归 | 57 passed，2 deselected；另 36 项相关检查通过 | 集成 JUnit（本地 `debug/ramp-hold-final-focused.xml`） |
| 最终四模式 HTTP→SQLite→Parquet | **4 passed** | 四模式 JUnit（本地 `debug/ramp-hold-four-mode-e2e.xml`） |
| 前端 | **181 passed / 16 files**；TypeScript 与生产构建通过 | frontend 测试及 build 输出 |
| Ruff、差异格式 | `ruff check perf_benchmark tests`、`git diff --check` 通过 | 无检查 warning |
| 核心体积 | **11,041 行**，相对验证 HEAD +46；软限制 11,000，超出 41 行 | 体积检查 21 passed；未压缩排版或调整分类规避 |
| 页面检查 | Workbench 与独立 HTML 正常展示，无浏览器错误 | Workbench 截图（本地 `debug/ramp-hold-workbench-final.png`）、HTML 截图（本地 `debug/ramp-hold-html.png`） |

完整回归后补齐了 Session timeline 展示及短桶对齐，相关组件、HTTP/存储集成和前端测试再验证通过。首轮完整回归发现的旧窗口数量及 Metrics mock 接口假设已同步修正，最终完整回归无失败。

50 项跳过包含显式启用的真实服务、外部官方数据集、可选 PIL、外部 Observation 栈及实时性能检查；完整清单保存在 JUnit。没有把跳过视为通过。本次未修改 Rust 或 Executor/公共请求准备生命周期，未执行不适用的 Rust 构建与 Executor 覆盖率门槛。

## 一次本机性能校准

在其他测试和本轮浏览器、结果服务停止后，执行一次现有 `tests/performance/test_client_overhead.py` 验收入口，保持原门槛，不补跑选择更好结果。完整 JSON、样本数量和阶段统计保存在 性能 JUnit（本地 `debug/ramp-hold-performance.xml`） 的 system-out 中。

| 级别 | 测量请求 | 失败 | TTFT p50 误差 | ITL p50 误差 | 原门槛结果 |
| --- | ---: | ---: | ---: | ---: | --- |
| C1 | 8 | 0 | +0.217458 ms | -0.0158335 ms | 通过；两项绝对误差 <1 ms |
| C1000 | 1,000 | 0 | +7.199875 ms | +0.0470205 ms | 通过；TTFT 误差及 ITL 绝对误差 <28 ms |

2 项通过，1.11 秒；每个级别另有等于并发数的预热请求。该结果只证明本次 macOS loopback 校准通过，不证明历史偶发长停顿已经修复，也不构成真实服务性能或版本性能回归结论。

## 可执行示例实跑

运行仓内 Mock 与 `examples/ramp-hold.yaml`，产生 Run `run-bfdf621b5b17`：D=5 秒，H=15 秒，C=2。

| 事实 | 结果 |
| --- | --- |
| 调度起点 | `1619748546614541 ns`；可靠 load_started 与最终事实一致 |
| hold 边界 | `1619753546614541, 1619768546614541)`，恰为 **15 秒** |
| hold / 执行状态 | `available` / `execution_status=succeeded` / `load_completed=true` |
| Attempt | offered=140，admitted=140，completed=140；请求 140 成功、0 失败、0 取消 |
| Session | offered=143，部分截止时尚未执行；Run 为 cancelled，CLI 退出码 1 |
| 排空 | 62.551417 ms；实际停止 offer 的时间独立保存 |
| 边界统计 | hold 带入完成 1、带出完成 2、延后准入 0 |

结果保存在 [SQLite（本地 `examples/debug/results/ramp-hold-001.db`）、同目录 `.db.archive/` 和 HTML（本地 `examples/debug/results/ramp-hold-001.html`）。保存路径相对 YAML 所在目录解析。Mock 只验证行为与事实链，不能用于推断模型性能或 GPU P/D 混合程度。

## 明确未验收的部分

1. **真实模型 E2E**：未配置 `PERF_BENCHMARK_REAL_E2E=1` 与 `PERF_BENCHMARK_SERVING_E2E_CONFIG`，缺少本次固定模型服务和数据集前置条件。
2. **严格性能版本对照**：没有固定、空闲的目标压测机，也没有同条件改动前后 CPU、RSS、尾延迟及极短坡道/大 C 对照。不能据本机校准宣称 ramp 降低客户端开销或提高服务吞吐。
3. **GPU 阶段解释**：客户端首输出边界不能直接证明服务端 P/D 混合；需要与服务端调度、KV/cache、GPU 观测在同条件下联合验证。

本轮创建的 Mock、浏览器会话与结果服务在检查后关闭。测试报告、截图、示例数据库和封存文件保留；不将这些生成物自动加入 Git。
