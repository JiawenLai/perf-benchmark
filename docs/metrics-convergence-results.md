# Metrics 收口验证（2026-09-03）

## 实现与正确性

公共 MetricsRuntime 负责事实隔离、批处理、身份校验、结果组装、发布和生命周期。
MetricsPlugin.create_backend(settings) 提供计算 Backend；standard 的 Python 函数计算单请求指标和 ITL，
DuckDB 保留统计样本并负责窗口、精确分位数、加权统计及重复实验聚合。
删除旧 bind/attach_response 运行接口及 standard/runtime.py，不新增兼容层或队列。

- `uv lock --check`、Ruff 和 `git diff --check` 通过。
- `uv run pytest -q`：434 passed、11 skipped，无 warning。
- `PERF_BENCHMARK_REAL_E2E=1 uv run pytest tests/e2e/test_openqa.py -m real_e2e -q`：2 passed，
  使用本机 qwen3.5:0.8b，覆盖流式 sweep 30 个 Turn 和非流式 10 个 Turn。
- 固定旧版结果对照：13 类请求、1,315 个聚合指标点；比较数值、单位、来源、availability、原因、
  窗口、计数及诊断。浮点比较容差为相对/绝对 1e-12，其余字段逐项相等。
- 独立假 Backend 验证深层事实隔离、AttemptResult 取值、线程所有权、空指标、错误身份、
  发布等待和初始化/消费/汇总/发布/释放失败的关闭行为。
- 核心物理行数 5,993，保持 ≤6,000；SQLite schema 4 / standard-window-v3 保持不变。

## 性能验收：未通过

在冻结的旧版和新版源码副本中，串行执行原始 guardrail：C=1000、预热 5 秒、测量 20 秒、
每请求 64 个事件、20 events/s、五场景各三轮独立进程。执行期间本任务不修改源码或运行其他测试；
未关闭系统和用户后台进程。基线是任务开始时的 HEAD，新版包含工作区已有的请求参数 Hook 并行改动，
因此这些测量不用于把所有变化归因于 Metrics。

两个版本均未满足全部场景、全部轮次 P99 ≤10 ms 的绝对门槛。旧版首次断言失败在 single，
新版在 multi；full 两个版本三轮全部超标。CPU 或中位数改善不替代尾延迟验收。

| 场景 | 旧版 P99 三轮（ms） | 新版 P99 三轮（ms） | CPU 核数中位数：旧→新 | 峰值 RSS 中位数（MiB）：旧→新 |
| --- | --- | --- | --- | --- |
| raw | 5.01 / 3.78 / 5.80 | 5.07 / 7.28 / 4.77 | 0.292 → 0.295 | 134.2 → 134.7 |
| single | 11.20 / 12.16 / 7.62 | 9.44 / 7.38 / 17.24 | 0.491 → 0.487 | 129.9 → 130.9 |
| multi | 8.74 / 16.30 / 15.07 | 19.74 / 15.01 / 21.35 | 0.498 → 0.518 | 135.4 → 139.7 |
| full | 25.39 / 27.94 / 36.50 | 39.54 / 17.54 / 19.30 | 0.765 → 0.671 | 285.7 → 272.9 |
| hook | 9.09 / 11.07 / 35.57 | 16.94 / 6.61 / 9.26 | 0.548 → 0.505 | 138.7 → 139.8 |

30 次测量均为 300 req/s，fatal、请求失败、取消、accuracy_errors、decoder_overloads 为零，
full 场景没有 writer 错误。full 的 CPU 与 RSS 中位数降低，但尾延迟仍超标且存在跨轮波动。
功能和测量语义验证通过，性能验收保持未通过；未放宽阈值、减少事件或修改指标定义。

原始测量、参数和前后源码 SHA-256 指纹见 [性能数据](metrics-convergence-performance.json)。
报告和 JSON 是客户端验收脚本的测量输出，不是新的生产 Run 持久化格式。
