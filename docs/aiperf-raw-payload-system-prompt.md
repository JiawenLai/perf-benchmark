# AIPerf raw payload 与 system prompt

对齐 AIPerf GitHub main [PR #1328](https://github.com/ai-dynamo/aiperf/pull/1328)，commit `3fc7d4c542`。这项修复**不在** PyPI `aiperf==0.13.0`。不要把 `aiperf==0.13.0` 当作该行为的来源。

本页只描述 `openai-chat` 的请求构造。不改 Observation，也不改 `formulas.py` 里的 TTFT / ITL / TPOT / E2E 公式。缓存命中和 TTFT 面对的是实际发出的请求体。

## 配置

`pipeline.executor.settings` 上的 run 级注入，对应 AIPerf 的 `--system-prompt` / `--system-prompt-file`。二者互斥。文件在数据集加载前读一次；相对路径相对 Run 配置所在目录。文本按 UTF-8 原样使用。

这个 prompt 作用在每个结构化 Session 的格式化请求上（会话范围的一条 system），不是按 Turn 再复制一份。本仓没有单独的 per-session prompt 字段。

```yaml
pipeline:
  executor:
    plugin: openai-chat
    settings:
      base_url: http://127.0.0.1:8000
      model: mock-model
      system_prompt: "You are a terse assistant."
      # system_prompt_file: prompts/system.txt
```

## 原样正文：拒绝，不静默丢弃

`context_mode=snapshot` 是本仓的 verbatim / `raw_payload`：录制的 JSON 对象按字节拼进请求，不经过 chat payload formatter。只要**任意** Turn 是 snapshot，同时又配置了上面的 system prompt，Run 在 `run.start` 之前失败。混部按 any，不是 all。

请求构造里仍保留同一条错误，避免绕过 load 检查后把 prompt 丢掉再发完。

错误说明冲突，并给出两条出路：把 system 写进 trace 正文，或改用结构化 Turn（`recorded` / `live`）。ShareGPT `multi_turn` 是结构化路径。OpenQA、单轮 ShareGPT、`openai-messages` 默认是 snapshot，不能和这项注入一起用。

## 结构化路径：线上只有一条 system

`recorded` 和 `live` 走 formatter。配置的 prompt 出现在实际 `messages` 里：

- 没有已有 system 时，插入一条 `{"role":"system","content": <prompt>}`。
- 已有领先 system 时，并进这一条，用空行 `\n\n` 连接。字符串和 content parts 拼出来的文本相同。
- 不另发第二份，也不写 `instructions`。数据集字节不被改写；同一次重放不会把 prompt 叠两次。

注入后的 `system_tokens_estimate` 标为不可用。准备阶段的 token 计划不含这段文本，不用旧数字冒充线上 prompt 的长度。`system_chars` / `text_chars` / `message_count` 在原计数可用时加上注入的字符。

## Responses

`openai-responses` 只有 snapshot 正文，没有结构化 formatter，也没有这项 system prompt 设置。chat/responses 那种「领先 system item + run 级 prompt 并成一条、去掉重复 `instructions`」在本仓 **N/A**。需要 system 时，把它写进 Responses snapshot 自己的 `instructions` 或 input。
