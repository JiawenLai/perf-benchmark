# 数据集 Normalization 目录

2026-10-20 日更按批次增加 Normalization Plugin：day-1 五个，day-2 八个。每个数据集一个 Plugin。Normalization 之间不共享数据集语义库。加载复用 Loader `hf-datasets`；BFCL 官方 Hub `load_dataset` 不可用，改为本地 JSONL。day-2 八个插件都不发出 `tools`。发出去的 Chat 快照只有 `messages`；模型名和采样参数由 Executor 追加。

## day-1

| plugin id | 场景 | 来源 | 许可 |
| --- | --- | --- | --- |
| `bfcl` | agent / tools | [gorilla-llm/Berkeley-Function-Calling-Leaderboard](https://huggingface.co/datasets/gorilla-llm/Berkeley-Function-Calling-Leaderboard) | Apache-2.0 |
| `swebench_verified` | agent / aicoding | [SWE-bench/SWE-bench_Verified](https://huggingface.co/datasets/SWE-bench/SWE-bench_Verified) | 上游仓库 [SWE-bench/SWE-bench](https://github.com/SWE-bench/SWE-bench) 为 MIT。Hugging Face 数据集卡未填写 license 字段 |
| `longbench_v2` | rag / long-context | [THUDM/LongBench-v2](https://huggingface.co/datasets/THUDM/LongBench-v2) | Apache-2.0 |
| `livecodebench` | coding | [livecodebench/code_generation_lite](https://huggingface.co/datasets/livecodebench/code_generation_lite) | 数据集卡 frontmatter 为 `cc`。加载脚本与 [LiveCodeBench/LiveCodeBench](https://github.com/LiveCodeBench/LiveCodeBench) 仓库声明 MIT。再分发前同时核对这两处 |
| `instructcoder` | aicoding / 投机解码 | [likaixin/InstructCoder](https://huggingface.co/datasets/likaixin/InstructCoder) | Hugging Face 数据集卡未声明 license（2026-10-20 核对）。再分发前需自行确认 |

示例配置在 `examples/`，对应 `pipeline.normalization.plugin`。样例 JSONL 只说明字段形状，不是官方全集。

## day-2

| plugin id | 场景 | 来源 | 许可 |
| --- | --- | --- | --- |
| `ifeval` | instruction-following | [google/IFEval](https://huggingface.co/datasets/google/IFEval) | Apache-2.0 |
| `math_500` | math-hard | [HuggingFaceH4/MATH-500](https://huggingface.co/datasets/HuggingFaceH4/MATH-500) | Hugging Face 数据集卡未填写 license（2026-10-20 核对）。题目来自 OpenAI MATH 子集，上游 [openai/prm800k](https://github.com/openai/prm800k) 为 MIT |
| `mbpp` | coding-synth | [google-research-datasets/mbpp](https://huggingface.co/datasets/google-research-datasets/mbpp) | CC-BY-4.0 |
| `bigcodebench` | coding-lib | [bigcode/bigcodebench](https://huggingface.co/datasets/bigcode/bigcodebench) | Apache-2.0 |
| `hotpot_qa` | rag-multihop | [hotpotqa/hotpot_qa](https://huggingface.co/datasets/hotpotqa/hotpot_qa) | CC-BY-SA-4.0 |
| `arena_hard` | chat-hard | [lmarena-ai/arena-hard-auto-v0.1](https://huggingface.co/datasets/lmarena-ai/arena-hard-auto-v0.1) | Apache-2.0 |
| `wildbench` | chat-wild | [allenai/WildBench](https://huggingface.co/datasets/allenai/WildBench) | 数据集卡为 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。GitHub 仓库 LICENSE 为 Apache-2.0。数据许可以数据集卡为准 |
| `mmlu_pro` | knowledge-mcq | [TIGER-Lab/MMLU-Pro](https://huggingface.co/datasets/TIGER-Lab/MMLU-Pro) | MIT |

## TraceLab

| plugin id | 场景 | 来源 | 许可 |
| --- | --- | --- | --- |
| `tracelab` | agent / 长度与时间线近似回放 | [uw-syfi/TraceLab](https://github.com/uw-syfi/TraceLab) `v0.0.2`。真实 Claude Code 与 Codex 会话 | 数据 [CC-BY-4.0](https://creativecommons.org/licenses/by/4.0/)，代码 Apache-2.0 |

## `bfcl`

首刀只接受 `subset: simple` 或 `subset: live_simple`。一行里的 `question` 必须是单轮 user 消息，`function` 文档包成 OpenAI `tools`。`id` 必须以该子集前缀开头（`simple_` 或 `live_simple_`）。

参数按 BFCL 官方类型表转换为 JSON Schema：根参数为 `object`，`dict`、`list` / `tuple`、`float`、`bool` 等类型在 `properties`、`items` 和 `additionalProperties` 中递归转换；默认值和枚举中的字面内容保持原样。未知类型及非对象根参数在准备阶段报错，不将无效类型发给服务。

官方类别文件是按行 JSON，扩展名却是 `.json`。数据集卡写明不要对 Hub 仓库调用 `load_dataset`。把 `BFCL_v3_simple.json` 或 `BFCL_v3_live_simple.json` 复制成 `.jsonl` 后，用 Loader `dataset: json` 读取。本仓库会把以 `{` 开头的 `.json` 当成单个 JSON 对象，因此真实文件必须使用 `.jsonl` 后缀。

BFCL 声明为以工具调用为核心的评测。`dataset.tool_content=text` 会在准备阶段直接拒绝，错误为 `bfcl: 该数据集以工具调用为核心，请用 tool_content=send`。`send` 仍按上面的规则发出 `tools`，不改变 BFCL 请求语义。

## `swebench_verified`

`problem_statement` 截断到 `max_chars` 后成为单轮 user。`patch`、`test_patch` 和 `eval_script` 不进入请求。Verified 全集约 500 行，Hub split 为 `test`。示例使用本地 JSONL；正式运行把 `dataset` 设为 `SWE-bench/SWE-bench_Verified`、`split` 设为 `test`。

## `longbench_v2`

`context`、`question` 和四个选项组成一条长 prompt，`answer` 只作为参考输出。`max_context_chars` 丢掉更长的 context；留下的 context 再截到 `truncate_chars`。`truncate_chars` 不能大于 `max_context_chars`。全集 503 行，Hub `load_dataset('THUDM/LongBench-v2', split='train')`。

## `livecodebench`

`version_tag` 必须是 `release_v1` … `release_v6` 之一。`limit` 是 100 到 200，只保留 `source_order` 小于该值的题。题面、标题和可选 starter code 组成 coding prompt；`private_test_cases` 不进入请求。

当前 `datasets` 不再执行仓库里的加载脚本。按钉住的 release 选择 JSONL：`release_v1` 只用 `test.jsonl`，`release_v2` 追加 `test2.jsonl`，直到 `release_v6` 包含 `test.jsonl` … `test6.jsonl`。用 Loader `dataset: json` 指向这些 `.jsonl`。

## `instructcoder`

`instruction` 与可选 `input` 组成 user，`output` 作为参考答案。`limit` 是 200 到 500，只保留前面的源行。Hub 文件是 `train.json` / `valid.json`，可用 `dataset: likaixin/InstructCoder`。

## `ifeval`

`prompt` 成为单轮 user。`instruction_id_list` 和 `kwargs` 不进入请求，也不写入 metadata。Hub `load_dataset('google/IFEval', split='train')`。示例是本地 JSONL。

## `math_500`

`problem` 按 GSM8K 句式组成 user：题面后换行，再接 “Please reason step by step, and put your final answer within \boxed{}.”。`answer` 只作为参考输出。`solution` 不进入请求。Hub split 为 `test`，500 行。

## `mbpp`

`config` 必须是 `sanitized`。`prompt` 成为 user。`code`、`test_list` 和 `test_imports` 不进入请求；`code` 只作为参考输出。正式加载：

```yaml
dataset: google-research-datasets/mbpp
split: test
load_kwargs:
  name: sanitized
```

sanitized 还有 `train`、`validation` 和 `prompt`。示例 JSONL 的 loader `split: train` 只是本地 json builder 的 split 名。

## `bigcodebench`

`split` 必须是 `v0.1.4`。用户消息只用 `instruct_prompt`。`complete_prompt`、`code_prompt`、`canonical_solution`、`test` 和 `doc_struct` 不进入请求。这些版本号在 Hub 上是 split。正式加载 `dataset: bigcode/bigcodebench`、`split: v0.1.4`。该 split 1140 行。本地 JSONL 示例的 loader split 仍是 `train`。

## `hotpot_qa`

`config` 必须是 `distractor`，`split` 必须是 `validation`。`context` 是 `{title, sentences}` 列表，拼成文本后按 `max_context_chars` 截断；问题本身不截断。用户消息是截断后的 context、空行、然后 `Question: {question}`。`answer` 只作为参考输出。`supporting_facts` 不进入请求。正式加载：

```yaml
dataset: hotpotqa/hotpot_qa
split: validation
load_kwargs:
  name: distractor
```

本地 JSONL 示例的 loader split 是 `train`。normalization 里的 `split: validation` 记录钉住的 Hub split。

## `arena_hard`

`turns[0].content` 成为单轮 user。后面的 turn 不进入请求。Hub `train` 有 500 条。`question_id` 作为样本 id。

## `wildbench`

`config` 必须是 `v2`。`conversation_input` 的 `role` 和 `content` 成为一条 snapshot 的 `messages`。`language`、`timestamp`、`toxic` 和 `redacted` 不进入消息。任一 turn 的 `toxic` 或 `redacted` 为 true 时整行丢弃，不写成失败请求。`checklist`、`intent` 和 `references` 不进入请求；非空的 `references.gpt-4` 只作为参考输出。正式加载 `dataset: allenai/WildBench`、`split: test`、`load_kwargs.name: v2`。

## `mmlu_pro`

`split` 必须是 `test`。`question` 和 `options` 组成单轮 user，选项字母从 A 起，末尾要求只回答字母。`answer` 只作为参考输出。`cot_content`、`answer_index` 和 `src` 不进入请求。Hub `load_dataset('TIGER-Lab/MMLU-Pro', split='test')`。validation 只有 70 行，这个插件拒绝把 split 设成 `validation`。

## `tracelab`

`revision` 钉在 `v0.0.2`；省略时也是这个版本，其他值在数据集配置绑定并解析时报错。官方数据是 GitHub Release 的 JSONL，不是 Hub `load_dataset`。示例配置是 [examples/tracelab.yaml](../examples/tracelab.yaml)。样例 JSONL 只说明字段形状。

公开数据没有 prompt 和 response 正文。回放只近似长度和时间顺序，不是内容回放。输入长度取 `input_tokens_total`，输出长度取 `output_tokens`。同一 `session_id` 内按 `round_index`，再按该轮时间。Claude 取最早的 `text` 事件，Codex 取最早的 `usage_report`；没有该事件时用本轮最早的时间戳。发出的快照只有占位 `messages`。

缓存字段只写入 metadata，不进入请求：`prefix_tokens`、`newly_append_tokens`、`claude_uncached_input_tokens`、`claude_cache_creation_input_tokens`、`claude_cache_read_input_tokens`。前缀缓存接线不在范围内。

缺少或非法的必填字段抛 `ValueError`，不用 0 填充。`claude_cache_*` 和 `reasoning_output_tokens` 可以为 null。
