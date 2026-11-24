## 输入与适配

使用离线生成的 Token ID Parquet，保留非空的 `prompt` 整数数组、唯一 `id` 和正整数 `requested_output_tokens`。如提供 `input_tokens`，它要与 ID 数组长度相等。服务须接受 `/v1/completions` 的整数数组输入。
