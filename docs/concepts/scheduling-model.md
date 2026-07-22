# 调度模型

采样（选择哪些数据）与调度（什么时候发送）是两个独立层：

- `sampling.selector` 决定选择范围；
- `sampling.orderer` 决定选择后的顺序；
- `workload.kind` 决定并发、请求率、时间回放或会话调度；
- request middleware 负责协议请求和响应解析，不直接修改 scheduler 状态。
