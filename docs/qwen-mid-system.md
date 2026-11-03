# openai-chat：当前 Qwen3.5 模板中途 system 的临时兼容方案

Qwen/Qwen3.5-4B 自带的 `chat_template.jinja` 在消息循环里对非首条 `role=system` 执行 `raise_exception('System message must be at the beginning.')`。SGLang `run-795bc86d52f3` 与 vLLM `run-97a47be2c9d5` 因此对 `openai-messages` 档案 `openai_messages/sample.jsonl` @3655e41b786d（SWE 快照 `swe_bench_openai_new_matched_v6`）返回 HTTP 400，且没有 usage。16/16 条在同一模板上离线复现该错误。证据见 `benchmarks/real_serving_validation_2026_10_28/normalization_results.md`，开放项见同目录 `comparison_tables_and_open_issues.md` 与 `RESULTS.md`。

## 问题归类

这是当前已验证的 Qwen3.5-4B 模板兼容性限制，不是 perf-benchmark 的 Normalization、OpenAI Messages 协议或默认请求构造 bug；下述做法是显式临时规避，不计入本工具 bug 修复。不能由这一份模板推断整个 Qwen 家族或 DeepSeek 等其他模型的限制。其他模型继续使用各自的模板，不自动应用 Qwen 模板或改写其消息。

临时模板保留原消息的角色、位置、内容和工具，只让当前模板能够渲染非首条 system。请求可执行的验证不等于模型经过了此类消息位置的训练，也不证明答案质量或与其他模板语义等价；验证结果应注明模板 id/SHA，不能混作原库存模板条件下的性能结果。

## 当前部署采用的规避

2026-11-02 的 Windows 验证为当前 Qwen3.5-4B 服务显式设置 `--chat-template /qa/chat_template.jinja`，模板 SHA256 为 `c4c68a0fa17dec6d5c20437be80c6ef349586c514ea2b6590ccc612d45921980`。客户端 `qwen_mid_system` 保持默认 `off`，没有开启任意请求模板信任，也没有修改模型目录里的库存模板或 Normalization 逻辑。原失败证据保留，后续成功记录归类为“临时模板规避后的功能验证”。换用其他模型时不继承该 Qwen 专用模板。

## 策略

`openai-chat` 执行器设置 `qwen_mid_system`：

| 值 | 行为 |
| --- | --- |
| `off`（默认，可省略） | 不读取快照，不增加字段。其他插件没有这个设置。 |
| `render_in_place` | 仅供显式选择该兼容方案时使用：消息里存在下标大于 0 的 `system` 时，给请求附上临时 Qwen3.5-4B 模板。当前验证部署未启用此客户端策略。 |

临时模板只替换那一处 `raise_exception`：非首条 system 仍按 `role=system` 渲染为 `<|im_start|>system`，正文用模板里已经算好的 `content`。不删除、不改写、不挪动 `messages`、`tools` 或 tool result。没有中途 system 时，即使开了策略也不附模板，服务端继续用自己的模板。

请求同时写入两处相同模板，对应 tip 上两台引擎的入口：

- vLLM 0.29 读取顶层 `chat_template`。
- SGLang 0.5.20 把 `chat_template_kwargs` 传给 `apply_chat_template`，该函数接受 `chat_template`。顶层字段会被 SGLang 忽略，不作为第二条语义。

当前已读取的 vLLM 0.32.0 `OnlineRenderer` 在渲染前额外检查模板信任设置：默认
`trust_request_chat_template=False` 时，请求顶层 `chat_template` 或
`chat_template_kwargs.chat_template` 任一存在都会被 HTTP400 拒绝。使用此客户端策略前，服务必须显式允许
`--trust-request-chat-template`。仅打开客户端 `render_in_place` 不能越过该服务策略；本工具不会自动改服务设置。
也可由服务启动时加载经过审阅的固定模板，此时保持客户端策略为 `off`，原消息和工具仍原样发送。
这些是明确选择的模板渲染策略，不改变原失败记录或协议的成功判定。

调用方已经提供 `chat_template` 时，策略直接失败，不覆盖。快照里本来就有 `chat_template` 或 `chat_template_kwargs` 时，只把模板并进这个信封，避免 JSON 出现重复键；`messages` 与 `tools` 仍与合并前的副本相等。没有这两个键时，快照内层字节原样拼接，模板只出现在参数前缀。

`system_prompt` 与 snapshot 正文仍然互斥，这条策略不放宽该限制。

## 审计

命中策略时：

- 日志 `perf_benchmark.plugins.executor.openai_chat.qwen_mid_system` 记录策略名、模板 id、模板 sha256、中途 system 的下标，以及 roles / messages / tools 未改。日志不写消息正文。
- Turn 请求事实的 `metadata.qwen_mid_system` 保存同一组结构：`source_roles` 与 `sent_roles`、`messages_unchanged`、`tools_unchanged`、`tool_messages_unchanged`、`body_rewrite`（`none` 或 `envelope_chat_template_only`）和 `transform`。
- 线上请求体里的 `messages` / `tools` 就是送出的副本；附带的 `chat_template` 就是实际渲染规则。同一份消息用未修补的 Qwen3.5-4B 模板仍会抛出原来的 `System message must be at the beginning.`。

库存模板文件是 `perf_benchmark/plugins/executor/openai_chat/qwen3_5_4b_chat_template.jinja`，与 Hub 上 `Qwen/Qwen3.5-4B` 的 `chat_template.jinja` 一致。运行时替换发生在内存里，不改这个文件。

2026-11-02 固定部署的模型模板与库存模板文本一致，原始SHA差异仅来自CRLF/LF。
该轮原始 `openai-messages` 首快照含23条消息、15个工具，非首条system在下标2、13；默认策略为off，
messages/tools与源数据相等。实际服务的内部会话预处理会将OpenAI字符串tool arguments解析为mapping，
不能把省略该步骤的本地原始JSON模板调用错误误记为服务错误。具体离线构造与固定服务源码证据见
`benchmarks/reports/windows-serving-2026-11-02-fix-remaining/openai-messages/`；其中本地token计数不是服务usage。

```yaml
executor:
  plugin: openai-chat
  settings:
    qwen_mid_system: render_in_place
```

模板仍可能因上下文长度、工具参数形状或其他 `raise_exception` 拒绝请求。那是另一条失败，不是把角色改掉之后的通过。
