# 闭环模式

`closed-loop` 在每个并发点保持目标数量的在途请求：一个请求完成后才补入下一个。
Application 会把每个点冻结为 Trial input，并统一调用 `LoadEngine.run_trial(...)`。该模式
由容量补位驱动，不会产生 Permit。

```toml
[trials]
kind = "closed-loop"
concurrencies = [1, 4, 8]
measured_candidates_count = "x10"
repetitions = 3
max_duration = "2m"

[trials.allocation]
points = "reuse"
repetitions = "disjoint"
on_exhaustion = "cycle"
```

`concurrencies` 不允许重复。`measured_candidates_count` 可以是每个 Trial 的固定数量，也可以是
`"xN"`，表示按该 Trial 的并发上限乘以 `N`。`max_duration` 使用 `ms`、`s`、`m`
或 `h` 后缀。

```bash
uv run perf-benchmark run --config closed-loop.toml \
  --set trials.concurrencies=[16]
```
