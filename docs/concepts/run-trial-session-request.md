# Run、Trial、Session、Turn、Request

- **Run**：一次完整执行，包含 effective config、数据集 manifest、selection 和一个或多个 Trial。
- **Trial**：一个具体 workload 参数下的可比较实验单元；sweep 会创建多个 Trial。
- **Session**：会话型 workload 中的一条多轮会话。
- **Turn**：Session 中的一个轮次。
- **Request**：实际发送到模型服务的一次请求。

结果事实按这些层级存储，报告通过查询事实和派生指标生成，不把报告摘要当作事实源。
