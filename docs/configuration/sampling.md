# Sampling 配置

```toml
[sampling]
selector = "random-without-replacement"
orderer = "random"
count = 1000
seed = 2024
input_tokens_min = 128
input_tokens_max = 8192
output_tokens_min = 32
output_tokens_max = 1024
```

selector：`all`、`first`、`random-without-replacement`、`per-group-quota`。

orderer：`preserve`、`historical-start-time`、`random`。

`per-group-quota` 需要同时提供 `per_group_count` 和 `group_field`，其中 `group_field` 为 `user_key` 或 `group_key`。长度过滤发生在配额、随机和排序之前。
