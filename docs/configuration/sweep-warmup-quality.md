# Sweep、Warmup 与 Quality

## Sweep

```toml
[sweep]
concurrencies = [1, 2, 4, 8, 16]
trial_data_policy = "reuse"
units_per_trial = 1000
auto_tune = false
length_pairs = [[512, 128], [2048, 256]]
search_method = "binary"
concurrency_tolerance = 1
threshold_tolerance_pct = 5
```

`search_method` 支持 `binary` 和 `interpolated`。`auto_tune` 需要至少两个递增种子并发值，并且必须配置 `quality.capacity`。

## Warmup

```toml
[warmup]
ratio = 0.1
concurrency = 4
data_source = "trial-prefix"
```

`requests` 与 `ratio` 必须二选一；`ratio` 范围为 `(0, 1]`。

## Quality

`quality.goodput` 使用 TTFT、E2E、TPOT、decode throughput 条件；`sweep_guard` 和 `capacity` 使用请求吞吐、输出吞吐、延迟分位数和 decode throughput 分位数。`*_logic` 支持 `all` 和 `any`。
