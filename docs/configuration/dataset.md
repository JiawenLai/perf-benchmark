# Dataset 配置

```toml
[dataset]
path = "data.jsonl"
format = "jsonl"
adapter = "openai-messages"
builder = "independent"
work_dir = "work"
memory_budget_mb = 512
ingest_batch_rows = 500
ingest_batch_bytes = 33554432
prefetch_units = 256
prefetch_bytes = 67108864
cache_policy = "reuse"
cache_ttl_hours = 168
```

`format` 支持 `jsonl`、`json-array`、`json-object`、`json-object-arrays`、`directory`、`arrow`、`huggingface`、`synthetic-token`、`csv`、`xlsx`、`parquet`。

`adapter` 支持 `openai-messages`、`openai-completions`、`openai-embeddings`、`openai-rerank`、`openai-audio`、`time-replay`、`costrict`、`mapped-chat`、`conversation-recipe`。

会话 builder 的 `allow_user_key_fallback` 和 `idle_gap_seconds` 只能在 `builder = "conversation"` 时使用。
