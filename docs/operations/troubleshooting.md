# 常见问题

## 配置校验失败

先执行：

```bash
uv run perf-benchmark validate --config case.toml
```

重点检查 workload 需要的 unit capability、protocol 与 adapter 的 input capability、
session context、Trial Planner 约束以及 Results 目的地。

## 远端不可达

正式压测前会检查连通性。检查失败时不会开始压测；如果运行中推送失败，保留 SQLite 并使用 `sync-remote` 重试。

## 报告显示 `-`

`-` 表示该原始数据在协议或服务响应中不存在，例如 speculative decoding 字段缺失，不代表统计代码删除了该列。
