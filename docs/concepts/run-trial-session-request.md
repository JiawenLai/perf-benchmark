# Run、Trial、Session、Turn、Request

- **Run**：一次完整执行，包含 effective config、数据集 manifest、selection 和一个或多个 Trial。
- **Trial**：一个具体 workload 参数下的可比较实验单元；sweep 会创建多个 Trial。
- **Session**：会话型 workload 中的一条多轮会话。
- **Turn**：Session 中的一个轮次。
- **Request**：实际发送到模型服务的一次请求。

每执行一次 `perf-benchmark run` 都会生成新的 `run_id`。没有 `[sweep]` 时通常是“1 Run × 1 Trial”；配置 `[sweep]` 后是“1 Run × 多个 Trial”。在 shell 循环中调用命令 5 次属于“5 Run × 每个 Run 1 Trial”，不是同一个 Run 下的 5 个 Trial。

结果事实按这些层级存储，报告通过查询事实和派生指标生成，不把报告摘要当作事实源。
