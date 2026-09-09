# Stage 生命周期计时验证（2026-09-08）

## 已完成

八个 Stage 的开始/终态、单调耗时和墙钟时间写入已有 SQLite Run measurements，并在 Grafana
客户端模块的两张表展示。无需开启 Observation 或请求 Trace。阶段生命周期可以重叠，
不解释为 Plugin 独占 CPU 时间；具体边界见 [运行观测](run-observation.md#stage-event-与阶段耗时)。

## 验证证据

- `uv lock --check` 通过。
- 全量 `uv run pytest`：843 passed、13 skipped，380.88 秒，无 warning。
  本机输出：`/tmp/stage-timing-full.log`。
- 核心为 8,999 行；未调整职责分类或 9,000 行门槛。
- 新增行为测试覆盖：全部阶段持久化、Exporter 失败后补记、Metrics finalize 失败、
  取消终态独占、墙钟回拨、未记录/未启动/运行中状态、提交快照隔离、只读 HTTP 与服务重启。
- 10,000 次并发变化 event 加 10,000 次请求完成 event 不读取新增阶段时钟，
  也不读取 EventDispatcher 诊断时钟；阶段开始/取消两次转换只提交两份快照。
  全量回归后再次单独执行了强化后的负向热路径测试。
- 原生 Grafana 浏览器确认两表双列、Stage 顺序、完整日期与毫秒显示、八行终态及实际耗时。
  两个新增面板通过真实 Grafana datasource 查询，均返回非空数据且无错误。
  查询证据位于 `results/single-dashboard-20260908/stage-timing/query-validation.json`。

## 模拟 Run

本机 fixture 使用实际 Coordinator、Go HTTP Executor、Metrics 和 SQLite Saver，请求目标为 mock SSE。
完成 Run 为 `run-750a0f51e489`，取消 Run 为 `run-a78bd1d02848`，数据库分别位于
`results/single-dashboard-20260908/stage-timing/basic.db` 与 `trace-on.db`。
完成 Run 保存全部八个终态；取消 Run 的 scheduler/executor 状态为 cancelled，Metrics/Saver/Exporter 正常收尾。

示例实测生命周期：Loader 约 2.294 秒、Normalization 约 27.267 ms、Selector 约 27.210 ms、
Executor 约 14.192 秒、Scheduler 约 13.708 秒、Metrics 约 13.716 秒、Saver 约 14.300 秒、Exporter 约 87.963 ms。
这些值用于验证计时和显示，运行时同时存在测试负载，不能用于评估性能或推断真实模型服务能力。

## 性能和持久化边界

请求/Turn/chunk 热路径未增加计时、队列或 IPC 调用；只有八个 Stage 的开始与终态各读一次单调时钟，
生命周期快照使用已有单 writer 队列。没有执行新的真实模型/GPU 性能验收，也没有声称零开销或
C1000/Observation 非干扰阈值已经通过。

Saver 建库前的阶段记录暂存在有界内存，建库后发布；在建库前失败则没有可查询数据库。
Exporter 自身的最终耗时只能在 export 返回后提交，导出时读取不到自己的最终耗时。
Saver finalize 保留 backend 开启，接受这些低频补记，close 前确认提交。
