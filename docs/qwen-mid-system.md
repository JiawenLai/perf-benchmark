# openai-chat：Qwen 中途 system 的可选模板

Qwen/Qwen3.5-4B 自带的 `chat_template.jinja` 在消息循环里对非首条 `role=system` 执行 `raise_exception('System message must be at the beginning.')`。SGLang `run-795bc86d52f3` 与 vLLM `run-97a47be2c9d5` 因此对 `openai-messages` 档案 `openai_messages/sample.jsonl` @3655e41b786d（SWE 快照 `swe_bench_openai_new_matched_v6`）返回 HTTP 400，且没有 usage。16/16 条在同一模板上离线复现该错误。证据见 `benchmarks/real_serving_validation_2026_10_28/normalization_results.md`，开放项见同目录 `comparison_tables_and_open_issues.md` 与 `RESULTS.md`。

## 策略

`openai-chat` 执行器设置 `qwen_mid_system`：

| 值 | 行为 |
| --- | --- |
| `off`（默认，可省略） | 不读取快照，不增加字段。其他插件没有这个设置。 |
| `render_in_place` | 仅当消息里存在下标大于 0 的 `system` 时，给请求附上修补后的 Qwen3.5-4B 模板。 |

修补只替换那一处 `raise_exception`：非首条 system 仍按 `role=system` 渲染为 `<|im_start|>system`，正文用模板里已经算好的 `content`。不删除、不改写、不挪动 `messages`、`tools` 或 tool result。没有中途 system 时，即使开了策略也不附模板，服务端继续用自己的模板。

请求同时写入两处相同模板，对应 tip 上两台引擎的入口：

- vLLM 0.29 读取顶层 `chat_template`。
- SGLang 0.5.20 把 `chat_template_kwargs` 传给 `apply_chat_template`，该函数接受 `chat_template`。顶层字段会被 SGLang 忽略，不作为第二条语义。

调用方已经提供 `chat_template` 时，策略直接失败，不覆盖。快照里本来就有 `chat_template` 或 `chat_template_kwargs` 时，只把模板并进这个信封，避免 JSON 出现重复键；`messages` 与 `tools` 仍与合并前的副本相等。没有这两个键时，快照内层字节原样拼接，模板只出现在参数前缀。

`system_prompt` 与 snapshot 正文仍然互斥，这条策略不放宽该限制。

## 审计

命中策略时：

- 日志 `perf_benchmark.plugins.executor.openai_chat.qwen_mid_system` 记录策略名、模板 id、模板 sha256、中途 system 的下标，以及 roles / messages / tools 未改。日志不写消息正文。
- Turn 请求事实的 `metadata.qwen_mid_system` 保存同一组结构：`source_roles` 与 `sent_roles`、`messages_unchanged`、`tools_unchanged`、`tool_messages_unchanged`、`body_rewrite`（`none` 或 `envelope_chat_template_only`）和 `transform`。
- 线上请求体里的 `messages` / `tools` 就是送出的副本；附带的 `chat_template` 就是实际渲染规则。同一份消息用未修补的 Qwen3.5-4B 模板仍会抛出原来的 `System message must be at the beginning.`。

库存模板文件是 `perf_benchmark/plugins/executor/openai_chat/qwen3_5_4b_chat_template.jinja`，与 Hub 上 `Qwen/Qwen3.5-4B` 的 `chat_template.jinja` 一致。运行时替换发生在内存里，不改这个文件。

```yaml
executor:
  plugin: openai-chat
  settings:
    qwen_mid_system: render_in_place
```

模板仍可能因上下文长度、工具参数形状或其他 `raise_exception` 拒绝请求。那是另一条失败，不是把角色改掉之后的通过。
