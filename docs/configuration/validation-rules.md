# 配置校验规则

常见校验规则：

- `openai-embeddings` 和 `openai-rerank` 不能 `stream = true`；
- 会话 workload 必须使用 conversation builder；
- request workload 必须使用 independent builder；
- `sweep` 当前只支持 fixed-concurrency；
- `cycle` 必须配置有限 `duration_s`；
- `per-group-quota` 需要分组字段和配额；
- `append-actual-output` 的 `max_bytes` 必须为正整数；
- `save_local=false` 时必须启用远端；
- `push_remote=true` 时必须存在 `[output.remote]`。

推荐先运行：

```bash
uv run perf-benchmark validate --config case.toml
```
