## 输入与适配

准备 JSONL，每行保存一次请求。用唯一的 `id` 标识这轮请求，用相同的 `token_name` 把多轮归入同一会话，`created` 决定会话内的回放顺序。`messages` 保存当时发送的完整历史，也可附上当时的 `tools`。下面两行构成一个两轮会话。

```json
{"id":"fix-1","token_name":"fix","created":"2026-11-01T10:00:00Z","messages":[{"role":"user","content":"定位解析器中的错误。"}],"response_body_content":"空数组会越界。"}
{"id":"fix-2","token_name":"fix","created":"2026-11-01T10:01:00Z","messages":[{"role":"user","content":"定位解析器中的错误。"},{"role":"assistant","content":"空数组会越界。"},{"role":"user","content":"为这个输入写个测试。"}]}
```

从 LongCodeBench 或 SWE-bench 的运行记录导出这种逐轮轨迹后，在工作台选择「多轮编码对话 · 首轮预热并压测（vLLM）」。对这个例子，正式会话数和预热会话数均填 1，先发送一条首轮预热，再正式回放两轮。原始 SWE-bench Verified 题面可以用 [swebench_verified](swebench_verified.md) 进行单轮压测。
