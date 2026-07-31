# Run、Trial、Session、Turn、Logical Request、Attempt、Permit

- **Run**：一次完整执行，包含 effective config、数据集 manifest、selection 和一个或多个 Trial。
- **Trial**：一个具体 workload 参数下的可比较实验单元；sweep 会创建多个 Trial。
- **Session**：会话型 workload 中的一条多轮会话。
- **Turn**：Session 中的一个轮次。
- **Logical Request**：由独立数据 unit 或一个 Session Turn 产生的一次工作负载需求，只有一个终态。
- **Attempt**：Logical Request 的一次真实协议执行；retry 会保留 Logical Request ID，并生成新的 Attempt ID。
- **Permit**：open-loop arrival 产生的一次准入机会；无法使用时成为 Unmet Permit，不等同于 Request failure。

每执行一次 `perf-benchmark run` 都会生成新的 `run_id`。省略 `[trials]` 或绑定
`kind="single"` 时通常是“1 Run x 1 Trial”；绑定 `kind="sweep"` 后是“1 Run x 多个 Trial”。
在 shell 循环中调用命令 5 次属于“5 Run x 每个 Run 1 Trial”，不是同一个 Run 下的 5 个 Trial。

结果事实按这些层级存储。headline totals、throughput 和 goodput 以 Logical Request 为口径，Attempt
逐次保存以审计真实协议执行数量；报告通过查询事实和派生指标生成，不把报告摘要当作事实源。
