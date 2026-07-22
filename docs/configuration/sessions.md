# 会话配置

会话 workload 需要 `dataset.builder = "conversation"`。

## Context

```toml
context = { kind = "recorded" }
context = { kind = "append-actual-output", max_bytes = 67108864 }
```

`append-actual-output` 将实际输出追加到后续 turn 的上下文，并通过 `max_bytes` 限制单会话内存；超限时会话失败且不会留下半追加上下文。

## Error policy

`error_policy` 支持 `end-session`、`retry-turn`、`skip-turn`、`abort-trial`。使用 `retry-turn` 时，`max_turn_retries` 是有界整数。

## Think time

支持 `zero`、`fixed`、`distribution`、`recorded-completion-gap` 和 `arrival-gap-approximation`。分布模式可选 `uniform`、`exponential`、`lognormal`，并需要符合对应的均值、标准差和上下界约束。
