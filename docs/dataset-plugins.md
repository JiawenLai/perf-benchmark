# 数据集 Normalization 目录

2026-10-20 日更按批次增加 Normalization Plugin：day-1 五个，day-2 八个。2026-10-21 再增加四个。2026-10-22 再增加三个。2026-10-26 再增加三个。2026-10-27 再增加四个：`frames`、`longwriter`、`helpsteer3`、`cruxeval`。每个数据集一个 Plugin。Normalization 之间不共享数据集语义库。加载复用 Loader `hf-datasets`；BFCL 与 Nemotron-Agentic 的官方 Hub `load_dataset` 不可用或会在 tools schema 上 cast 失败，改为本地 JSONL。day-2 八个插件都不发出 `tools`。day-3 里只有 `toucan` 和 `nemotron_agentic` 发出 OpenAI Chat `tools`；`terminalbench_traj` 与 `multihop_rag` 的快照只有 `messages`。day-4 里只有 `toolace` 发出 OpenAI Chat `tools`。day-5 里只有 `hermes_fc` 发出 OpenAI Chat `tools`；`numinamath_cot` 与 `belebele` 不发出 `tools`。day-6 四个插件都不发出 `tools`。2026-10-28 再增加三个：`aimo_validation_aime`、`codeforces`、`aya`。这三个插件都不发出 `tools`。2026-11-08 再增加四个：`openthoughts`、`openr1_math`、`opencodereasoning`、`opencode_instruct`。这四个插件都不发出 `tools`。2026-11-09 再增加五个：`agenttrove`、`pubmedqa`、`chinese_r1`、`qasper`、`codefeedback`。这五个默认不发出 `tools`；`agenttrove` 只在行上确实带有非空 `tools` 时，把它收成合法的 OpenAI JSON Schema 再发出。本批不是 Formal，也不记录 live pass rate。模型名和采样参数由 Executor 追加。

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

## day-3

| plugin id | 场景 | 来源 | 许可 |
| --- | --- | --- | --- |
| `toucan` | agent / MCP 多工具 | [Agent-Ark/Toucan-1.5M](https://huggingface.co/datasets/Agent-Ark/Toucan-1.5M) | Apache-2.0 |
| `nemotron_agentic` | agent / 多轮 tool-use | [nvidia/Nemotron-Agentic-v1](https://huggingface.co/datasets/nvidia/Nemotron-Agentic-v1) | CC-BY-4.0。Glaive 衍生部分另有 Apache-2.0 声明；再分发须保留 CC-BY-4.0 归因，不要写成只有 Apache |
| `terminalbench_traj` | agent / terminal 轨迹 | [yoonholee/terminalbench-trajectories](https://huggingface.co/datasets/yoonholee/terminalbench-trajectories) | Apache-2.0 |
| `multihop_rag` | rag / 新闻跨文档 | [yixuantt/MultiHopRAG](https://huggingface.co/datasets/yixuantt/MultiHopRAG) | ODC-BY。这是数据库许可，须归因；不是 Apache，也不是 MIT |

## day-4

| plugin id | 场景 | 来源 | 许可 |
| --- | --- | --- | --- |
| `global_mmlu` | knowledge-mcq / 多语 | [CohereLabs/Global-MMLU](https://huggingface.co/datasets/CohereLabs/Global-MMLU) | Apache-2.0 |
| `toolace` | agent / tool-use | [Team-ACE/ToolACE](https://huggingface.co/datasets/Team-ACE/ToolACE) | Apache-2.0 |
| `ds1000` | coding / 数据科学库 | [xlangai/DS-1000](https://huggingface.co/datasets/xlangai/DS-1000) | CC-BY-SA-4.0。这是 share-alike，不是 Apache，也不是 MIT |

## day-5

| plugin id | 场景 | 来源 | 许可 |
| --- | --- | --- | --- |
| `numinamath_cot` | math-hard CoT | [AI-MO/NuminaMath-CoT](https://huggingface.co/datasets/AI-MO/NuminaMath-CoT) | Apache-2.0 |
| `hermes_fc` | agent / tools | [NousResearch/hermes-function-calling-v1](https://huggingface.co/datasets/NousResearch/hermes-function-calling-v1) | Apache-2.0 |
| `belebele` | reading-mcq / 多语 | [facebook/belebele](https://huggingface.co/datasets/facebook/belebele) | CC-BY-SA-4.0。这是 share-alike，不是 Apache，也不是 MIT |

## day-6

| plugin id | 场景 | 来源 | 许可 |
| --- | --- | --- | --- |
| `frames` | rag-multihop / factuality | [google/frames-benchmark](https://huggingface.co/datasets/google/frames-benchmark) | Apache-2.0 |
| `longwriter` | long-output SFT | [zai-org/LongWriter-6k](https://huggingface.co/datasets/zai-org/LongWriter-6k) | Apache-2.0 |
| `helpsteer3` | preference / helpfulness | [nvidia/HelpSteer3](https://huggingface.co/datasets/nvidia/HelpSteer3) | CC-BY-4.0。这是署名许可，不是 Apache，也不是 MIT |
| `cruxeval` | code reasoning | [cruxeval-org/cruxeval](https://huggingface.co/datasets/cruxeval-org/cruxeval) | MIT |

本批 Hub 正文不进 Git。Mac 上的归档 SoT 是 `/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/repository/datasets`。仓库内相对路径是 `repository/datasets/`；其它环境使用同一相对路径，或部署时配置的等价目录。语料正文不进 Git，说明见 [本地语料资源](../repository/datasets/README.md) 和 [Git 文件边界](git-tracking.md)。CI 的 `examples/data/` JSONL 只覆盖字段映射。这些 fixture 不是后续 CLEAR 的唯一语料。CLEAR 真实下载在 Mac 上执行，并用各插件的 split、`max_rows` 或 `max_osl` 取子集；本仓库测试不访问 Hub。

## day-7

| plugin id | 场景 | 来源 | 许可 |
| --- | --- | --- | --- |
| `aimo_validation_aime` | contest AIME | [AI-MO/aimo-validation-aime](https://huggingface.co/datasets/AI-MO/aimo-validation-aime) | Apache-2.0 |
| `codeforces` | contest statements | [open-r1/codeforces](https://huggingface.co/datasets/open-r1/codeforces) | CC-BY-4.0。这是署名许可，不是 Apache，也不是 MIT |
| `aya` | multilingual open instruct | [CohereForAI/aya_dataset](https://huggingface.co/datasets/CohereForAI/aya_dataset) | Apache-2.0 |

2026-10-28 这三个插件同样复用 Loader `hf-datasets`，不新开 loader 家族。归档 SoT 仍是 `/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/repository/datasets`。`examples/data/` 里的 JSONL 不是 CLEAR 的唯一语料。真实下载 CLEAR 仍须在 Mac 上对归档子集执行。

## day-8

| plugin id | 场景 | 来源 | 许可 |
| --- | --- | --- | --- |
| `openthoughts` | multi-domain reasoning CoT | [open-thoughts/OpenThoughts-114k](https://huggingface.co/datasets/open-thoughts/OpenThoughts-114k) | Apache-2.0 |
| `openr1_math` | verified R1 math | [open-r1/OpenR1-Math-220k](https://huggingface.co/datasets/open-r1/OpenR1-Math-220k) | Apache-2.0 |
| `opencodereasoning` | competitive-coding reasoning | [nvidia/OpenCodeReasoning](https://huggingface.co/datasets/nvidia/OpenCodeReasoning) | CC-BY-4.0。这是署名许可，不是 Apache，也不是 MIT |
| `opencode_instruct` | coding-instruct at scale | [nvidia/OpenCodeInstruct](https://huggingface.co/datasets/nvidia/OpenCodeInstruct) | CC-BY-4.0。这是署名许可，不是 Apache，也不是 MIT |

2026-11-08 这四个插件同样复用 Loader `hf-datasets`，不新开 loader 家族，也不抽出跨数据集的 normalization 语义库。本批是插件注册，不是 Formal 验收，也不记录 live pass rate。归档 SoT 仍是 `/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/repository/datasets`。`examples/data/` 里的 JSONL 不是 CLEAR 的唯一语料。真实下载由 Mac 上的 flag 打开，见各插件小节。

## day-9

| plugin id | 场景 | 来源 | 许可 |
| --- | --- | --- | --- |
| `agenttrove` | agent traces at scale | [open-thoughts/AgentTrove](https://huggingface.co/datasets/open-thoughts/AgentTrove) | Apache-2.0 |
| `pubmedqa` | biomedical grounded QA / light RAG | [qiaojin/PubMedQA](https://huggingface.co/datasets/qiaojin/PubMedQA) | MIT |
| `chinese_r1` | 中文 R1 traces | [Congliu/Chinese-DeepSeek-R1-Distill-data-110k](https://huggingface.co/datasets/Congliu/Chinese-DeepSeek-R1-Distill-data-110k) | Apache-2.0 |
| `qasper` | long-document paper QA | [allenai/qasper](https://huggingface.co/datasets/allenai/qasper) | CC-BY-4.0。这是署名许可，不是 Apache，也不是 MIT。Hugging Face 数据集卡是许可来源；ModelScope 上的同名页写成了 Apache |
| `codefeedback` | coding-instruct mid scale | [m-a-p/CodeFeedback-Filtered-Instruction](https://huggingface.co/datasets/m-a-p/CodeFeedback-Filtered-Instruction) | Apache-2.0 |

2026-11-09 这五个插件同样复用 Loader `hf-datasets`，不新开 loader 家族，也不抽出跨数据集的 normalization 语义库。本批是插件注册，不是 Formal 验收，也不记录 live pass rate。CLEAR 键是 `agenttrove_norm`、`pubmedqa_norm`、`chinese_r1_norm`、`qasper_norm`、`codefeedback_norm`。归档 SoT 仍是 `/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/repository/datasets`。`examples/data/` 里的 JSONL 不是 CLEAR 的唯一语料。真实下载由 Mac 上的 flag 打开，见各插件小节。本仓库测试不访问 Hub。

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

## `toucan`

来源是 [Agent-Ark/Toucan-1.5M](https://huggingface.co/datasets/Agent-Ark/Toucan-1.5M)，许可 Apache-2.0。默认并且只接受 HF config `SFT`（约 119,287 行）。Kimi-K2、OSS、Qwen3 三个全量 config 不在本插件范围内，传入其他 config 会报错。

SFT 的 `messages` 和 `tools` 在 parquet 里通常是 JSON 字符串。插件同时接受 JSON 字符串和已经解析的 list。Swift 轨迹里的 `tool_call` / `tool_response` 会转成 OpenAI `assistant.tool_calls` 和 `role=tool`；源里没有 call id，插件按出现顺序生成 `call_1`、`call_2`。参数 schema 按 BFCL 同一套闸转成 JSON Schema：根为 `object`，`dict`→`object`、`float`→`number`、`list`→`array` 递归转换。`properties` 若是 JSON 字符串，会先解析再转换。

一条轨迹合成一个 snapshot。末尾那条没有 `tool_calls` 的 assistant 文本作为 `recorded_response`，不进入 outbound `messages`。outbound 至少要有一条 user，并带上 `tools`。`question` 不重复写进 messages，也不写入 metadata。`subset_name` 和 `target_tools` 只进 metadata。

`max_rows` 按 `source_order` 截断，超出的行直接跳过，不写日志。`max_isl` 用字符估算：把 outbound 消息正文、tool arguments 和 tools JSON 拼在一起，每 4 个字符算 1 个 token。超过上限的行跳过，并打一条 warning。tools JSON 计入这个估算，和 `bfcl` 把 `compact_json_text(tools)` 放进 `token_texts` 一样。这个估算只用于过滤，不是 tokenizer 写进 Turn 的 `estimated_input_tokens`。

空 `messages`、`tools` 不是 list、缺 user、参数 schema 非法，都抛 `ValueError` 或 `TypeError`，不会变成空样本。这是以工具调用为核心的数据集，`dataset.tool_content=text` 会在准备阶段拒绝。

示例是本地 JSONL，见 [examples/toucan.yaml](../examples/toucan.yaml)。不要把 Qwen3 / Kimi-K2 / OSS 全量拉进 CI。

## `nemotron_agentic`

来源是 [nvidia/Nemotron-Agentic-v1](https://huggingface.co/datasets/nvidia/Nemotron-Agentic-v1)。许可是 **CC-BY-4.0**，使用和再分发都要保留归因。数据集卡同时提到 Glaive 衍生部分另附 Apache-2.0；不要把整份数据标成只有 Apache。ModelScope 上的 `nv-community/Nemotron-SFT-Agentic-v2` 更大、许可同系，本插件不接入。

默认并且只接受 split `interactive_agent`（约 19,028 行）。`tool_calling`（约 316,094 行）会在 settings 里被拒绝，不进 CI。

Hugging Face datasets viewer 对 `tools.parameters` 的 cast 会失败：`properties` 的类型不一致，有的对象、有的是 JSON 字符串。不要假设 `load_dataset` 能读官方仓库。和 `bfcl` 一样，把 `data/interactive_agent.jsonl` 用 Loader `dataset: json` 直读。示例见 [examples/nemotron-agentic.yaml](../examples/nemotron-agentic.yaml)。

一条轨迹一个 snapshot。末尾 assistant 答案作为 `recorded_response`，不进入 outbound messages。中间的 user、assistant、tool 留在请求里，并带上 `tools`。`reasoning` 只进 metadata。消息上的 `reasoning_content` 不进入请求，也不做成单独的协议事件。

参数 schema 走和 `toucan` / `bfcl` 相同的 JSON Schema 闸，并会把 `properties` 以及其中的 JSON 字符串解析成对象后再做 `dict`/`float`/`list` 转换。缺 messages、tools 不是非空 list、schema 非法，都显式报错。`dataset.tool_content=text` 会拒绝。

## `terminalbench_traj`

来源是 [yoonholee/terminalbench-trajectories](https://huggingface.co/datasets/yoonholee/terminalbench-trajectories)，许可 Apache-2.0。它补的是 `tracelab` 的长度-only 回放和 `swebench_verified` 题面之间的缺口：Terminal-Bench 2.0 上有文本的 terminal / coding-agent 轨迹。不改 `tracelab`。

只保留 `steps` 能解析成非空 list 的行。源统计大约 34,462 / 52,104 行有轨迹。`steps` 缺失键会报错。值为 null、空串、JSON `null` 或 `[]` 的行跳过，并打 info 日志，不会变成空 messages。非法 JSON、非 list、未知 `src` 抛 `ValueError` 或 `TypeError`。

`src` 为 `user` / `agent` / `system` 时映射到 `user` / `assistant` / `system`，`msg` 成为 content。`tools` 里的 `fn` / `cmd` 文本化进同一条消息（`[tool fn=...]`），`obs` 成为下一条 user 文本（`[obs]`）。`cmd` 如果是字符串列表，用空格拼成一条命令。首刀不发出 Chat `tools`。相邻同 role 的文本会合并，避免空转。

identity 是 `trial_id`。metadata 保留 `task_name`、`agent`、`model`、`reward`。

`max_isl` 是正整数。`input_tokens` 为有限非负整数，或可整除的非负浮点时，用这个声明值过滤，并写回整数，避免 Host 把浮点当成非法 token。`input_tokens` 为 null 时按消息正文字符估算（4 字符约 1 token），**不会把 null 当成 0**。超过上限的行跳过并打 warning。

上游把 `obs` 截断到 5,000 字符。插件不再截断，文档里也不要把 `obs` 当成完整终端输出。示例见 [examples/terminalbench-traj.yaml](../examples/terminalbench-traj.yaml)。不要把 52,104 行全量塞进 CI。

## `multihop_rag`

来源是 [yixuantt/MultiHopRAG](https://huggingface.co/datasets/yixuantt/MultiHopRAG)，许可 **ODC-BY**。这是开放数据库许可，使用时要归因，不是 Apache，也不是 MIT。论文是 Tang 与 Yang 2024，[MultiHop-RAG: Benchmarking Retrieval-Augmented Generation for Multi-Hop Queries](https://arxiv.org/abs/2401.15391)，代码仓库是 [yixuantt/MultiHop-RAG](https://github.com/yixuantt/MultiHop-RAG)。

它和 `hotpot_qa`（CC-BY-SA-4.0，维基多跳）互补，是新闻跨文档 RAG 加文档 metadata。不并入 `hotpot_qa`，也不改 hotpot 的行为。

HF config 必须是 `MultiHopRAG`（约 2,556 条 query）。`corpus` config 不在本插件范围内。`query` 成为 user。`evidence_list` 里的 title、source、published_at、author、fact 拼进同一条 user，再按 `max_evidence_chars` 截断证据正文；问题本身不截断。证据为空、缺失或 null 时仍然产出只有 query 的 TurnDraft。`query` 为空或缺失则 `ValueError`，不静默跳过。

`answer` 只作为参考输出的 token 文本。`question_type` 只进 metadata。二者都不进入 outbound messages。本插件不产出 `tools`。

`question_type=null_query` 是数据集里的一种题型，通常没有 evidence，答案多为 “Insufficient information.”。它不是 JSON null 的 query。

示例见 [examples/multihop-rag.yaml](../examples/multihop-rag.yaml)。不要求加载 `corpus.json`。

## `global_mmlu`

来源是 [CohereLabs/Global-MMLU](https://huggingface.co/datasets/CohereLabs/Global-MMLU)，许可 Apache-2.0，ungated。Hub 已从 `CohereForAI/Global-MMLU` 改名；Loader 和文档都用 `CohereLabs/Global-MMLU`。不要再写 `CohereForAI`，datasets-server 会报 rename。它补的是 `mmlu_pro` 之外的多语选择题，包含中文。不并入 `mmlu_pro`。

HF config 是语言代码。默认 `language: zh`、`split: test`（zh test 约 14042 行）。省略这两项时也是这个默认值。`language` 必须是数据集上存在的 config：`am`、`ar`、`bn`、`cs`、`de`、`el`、`en`、`es`、`fa`、`fil`、`fr`、`ha`、`he`、`hi`、`id`、`ig`、`it`、`ja`、`ko`、`ky`、`lt`、`mg`、`ms`、`ne`、`nl`、`ny`、`pl`、`pt`、`ro`、`ru`、`si`、`sn`、`so`、`sr`、`sv`、`sw`、`te`、`tr`、`uk`、`vi`、`yo`、`zh`。`split` 只能是 `test` 或 `dev`。其它值在 settings 解析时报错。

正式加载：

```yaml
dataset: CohereLabs/Global-MMLU
split: test
load_kwargs:
  name: zh
```

`question` 与 `option_a` … `option_d` 组成单轮 user，字母固定 A–D，末尾要求只回答字母，句式与 `mmlu_pro` 相同。`answer` 必须是 `A`、`B`、`C` 或 `D`，只作为参考输出，不进入请求。没有 `tools`。样本 id 用 `sample_id`（例如 `abstract_algebra/test/0`）。

`subject` 和 `subject_category` 可以写入 metadata。`required_knowledge`、`time_sensitive`、`reference`、`culture`、`region`、`country`、`cultural_sensitivity_label` 和 `is_annotated` 只进 metadata，不进请求，也不当作过滤条件。空 `question`、缺任一选项、答案不是 A–D，都抛 `ValueError` 或 `TypeError`。

[CohereLabs/Global-MMLU-Lite](https://huggingface.co/datasets/CohereLabs/Global-MMLU-Lite) 是可选的同一插件子集：Loader 把 `dataset` 换成这个 id，`language` / `split` 仍然用本插件。Lite 不是首刀必需，CI 用本地 fixture，不拉全量多语。示例见 [examples/global-mmlu.yaml](../examples/global-mmlu.yaml)。

## `toolace`

来源是 [Team-ACE/ToolACE](https://huggingface.co/datasets/Team-ACE/ToolACE)，许可 Apache-2.0，ungated。单文件 `data.json`，Hub 默认 split `train`（约 11300 行）。它补的是 `bfcl` 和 `toucan` 之外的多轮工具调用。不并入这两个插件。

`system` 在说明文字之后嵌一段函数 JSON 数组，数组后面还有格式说明。插件用 JSON 解码器截取第一个非空对象数组；截不到或不是函数对象就报错，不静默跳过。函数名原样保留，可以含空格（例如 `Market Trends API`）。

参数走和 `bfcl` / `toucan` 相同的 JSON Schema 闸，并且递归：`dict`→`object`、`float`→`number`、`list`→`array`。ToolACE 还使用 `int`，闸把它收成 `integer`。根参数必须是 `object`。未知类型报错。转换后的 `tools` JSON 计入 `token_texts`，和 `bfcl` / `toucan` 一样。

`conversations` 是 ShareGPT `{from, value}`，`from` 只接受 `user`、`assistant`、`tool`。首刀是 textify：助手的方括号调用（例如 `[Market Trends API(trend_type="MARKET_INDEXES", country="us")]`）留在 assistant `content`，同时仍然发出 `tools`。v1 不把方括号解析成 OpenAI `tool_calls`，也不合成 `tool_call_id`；这是后续项。最后一条没有方括号调用的 assistant 作为 `recorded_response`，不进入 outbound messages。outbound 至少一条 user，并带上 `tools`。`system` 只用来解析函数，不整段写进 messages，避免把同一份函数 JSON 再发一遍。

没有函数列表、`conversations` 为空、schema 非法，都抛 `ValueError` 或 `TypeError`。这是以工具调用为核心的数据集，`dataset.tool_content=text` 会在准备阶段拒绝。

示例是本地 JSONL，见 [examples/toolace.yaml](../examples/toolace.yaml)。不要把 11300 行全量塞进 CI。正式加载 `dataset: Team-ACE/ToolACE`、`split: train`。

## `ds1000`

来源是 [xlangai/DS-1000](https://huggingface.co/datasets/xlangai/DS-1000)，许可 **CC-BY-SA-4.0**。这是 share-alike：衍生作品再分发时要使用相同许可。它不是 Apache，也不是 MIT。使用和对外分发的合规由使用方负责。它和 `hotpot_qa` 同属 CC-BY-SA-4.0。场景是数据科学库编程（Pandas、NumPy 等），不并入 `livecodebench`、`mbpp` 或 `bigcodebench`，也不执行数据集自带的测试 harness。

`split` 必须是 `test`（1000 行）。省略时也是 `test`。`prompt` 成为单轮 user。`reference_code` 只作为 `recorded_response` 和参考输出，不作为 outbound assistant。`metadata.problem_id` 是样本 id（`ds1000-{problem_id}`）。`library`、`perturbation_type` 以及 `library_problem_id`、`test_case_cnt`、`perturbation_origin_id` 可以写入 metadata。

`code_context` 含测试生成代码。首刀禁止把它拼进 user，也禁止写入会发出去的请求。插件不提供把它送出的 settings。空 `prompt`、缺 `reference_code`、缺 `metadata.problem_id` 抛 `ValueError` 或 `TypeError`。没有 `tools`。

正式加载 `dataset: xlangai/DS-1000`、`split: test`。示例见 [examples/ds1000.yaml](../examples/ds1000.yaml)。本地 JSONL 的 loader split 仍是 `train`。

## `numinamath_cot`

来源是 [AI-MO/NuminaMath-CoT](https://huggingface.co/datasets/AI-MO/NuminaMath-CoT)，许可 **Apache-2.0**，ungated。Config 是 `default`。`test` 100 行，`train` 约 859494 行。它补的是 `math_500` 之外的大规模数学 CoT。不并入 `math_500` 或 `gsm8k`。

默认 `split: test`。省略时也是 `test`。`split` 只能是 `test` 或 `train`。`train` 必须同时给出正整数 `max_rows`，否则 settings 解析失败；`max_rows` 按 `source_order` 截断，超出的行跳过，不写成失败请求。`test` 可以不设 `max_rows`。可选 `source` 是非空字符串，用来只保留该 `source` 的行（例如 `aops_forum`、`cn_k12`、`synthetic_math`）；插件不枚举全部 source，空字符串或非字符串会报错。不匹配的行跳过。

`problem` 按 GSM8K / `math_500` 句式组成单轮 user：题面后换行，再接 “Please reason step by step, and put your final answer within \boxed{}.”。`solution` 只作为 `recorded_response` 和参考输出，不作为 outbound assistant。`messages` 是同一题的 chat 副本，首刀不读，不进入请求，也不写入 metadata，避免和 `problem` / `solution` 两条路径漂移。`source` 只进 metadata。没有 `tools`。样本 id 是 `numinamath_cot/{split}/{source_order}`。

空 `problem`、缺 `problem`、`solution` 不是非空文本，都抛 `ValueError`。正式加载 `dataset: AI-MO/NuminaMath-CoT`、`split: test`。示例见 [examples/numinamath-cot.yaml](../examples/numinamath-cot.yaml)。本地 JSONL 的 loader split 仍是 `train`。不要把 train 全量塞进 CI。

## `hermes_fc`

来源是 [NousResearch/hermes-function-calling-v1](https://huggingface.co/datasets/NousResearch/hermes-function-calling-v1)，许可 **Apache-2.0**，ungated。首刀 config 锁定 `func_calling_singleturn`（约 1893 行）。Hub split 名是 `train`。`func_calling`、`glaive_func_calling`、`json_mode_agentic`、`json_mode_singleturn` 不在本插件范围内，传入其他 config 会报错。它补的是 `bfcl`、`toolace`、`toucan` 之外的 OpenAI tools JSON。不并入这几个插件，也不并入 `nemotron_agentic`。

`tools` 是 OpenAI function 定义的 JSON **字符串**。插件 `json.loads`；非法 JSON、空列表、非列表都报错，不静默跳过。已经解析好的 list 也接受。参数走和 `bfcl` / `toucan` / `toolace` 相同的 JSON Schema 闸（#45），并且递归：`dict`→`object`、`float`→`number`、`list`→`array`，`int`→`integer`。根参数必须是 `object`。未知类型报错。转换后的 `tools` JSON 计入 `token_texts`。

`conversations` 是 ShareGPT `{from, value}`。`from` 只接受 `system`、`human`、`gpt`，分别变成 `system`、`user`、`assistant`。首刀是 textify：助手正文里的 `<tool_call>…</tool_call>` 留在 assistant `content`。不把这段文本解析成 OpenAI `tool_calls`，也不合成 `tool_call_id`；源里没有该字段就不发明。bracket→`tool_calls` 是后续项。最后一条**没有** `<tool_call>` 的 assistant 可以作为 `recorded_response`，不进入 outbound messages。outbound 至少一条 user，并带上合法 `tools`。

system 里常有一段 `<tools>…</tools>`，内容和独立的 `tools` 列重复。已经从 `tools` 列发出 tools 时，插件删掉这个 XML 块，保留块外面的说明文字；删完变成空的 system 消息会丢掉。未闭合的 `<tools>` 报错。这样工具定义不会在 system 正文和 `tools` 里各计一次。

没有合法 tools、`conversations` 为空、没有 user、schema 非法，都抛 `ValueError` 或 `TypeError`。这是以工具调用为核心的数据集，`dataset.tool_content=text` 会在准备阶段拒绝。样本 id 用源 `id`。`category`、`subcategory`、`task` 可以写入 metadata。

示例是本地 JSONL，见 [examples/hermes-fc.yaml](../examples/hermes-fc.yaml)。不要把全量塞进 CI。正式加载：

```yaml
dataset: NousResearch/hermes-function-calling-v1
split: train
load_kwargs:
  name: func_calling_singleturn
```

## `belebele`

来源是 [facebook/belebele](https://huggingface.co/datasets/facebook/belebele)，许可 **CC-BY-SA-4.0**。这是 share-alike：衍生作品再分发时要使用相同许可。它不是 Apache，也不是 MIT。使用和对外分发的合规由使用方负责。它和 `hotpot_qa`、`ds1000` 同属 CC-BY-SA-4.0。场景是多语阅读理解选择题（122 个方言 config，每个 `test` 900 行），包含 `zho_Hans`。这和 `global_mmlu` / `mmlu_pro` 的知识选择题不是同一题型。不并入这两个插件。

默认 `language: zho_Hans`、`split: test`。省略时也是这个默认值。`language` 必须是数据集上存在的 dialect config（例如 `zho_Hans`、`zho_Hant`、`eng_Latn`）；`zh` 不是 Belebele 的 config。`split` 只能是 `test`。其它值在 settings 解析时报错。行内 `dialect` 必须和 `language` 一致。

正式加载：

```yaml
dataset: facebook/belebele
split: test
load_kwargs:
  name: zho_Hans
```

`flores_passage`、`question` 和 `mc_answer1` … `mc_answer4` 组成单轮 user：先是 passage，空行，然后问题，再是 `A.` 到 `D.` 四个选项，末尾要求只回答字母，句式与 `global_mmlu` / `mmlu_pro` 相同。`correct_answer_num` 必须是字符串 `"1"`、`"2"`、`"3"` 或 `"4"`，依次对应字母 A–D。它不是整数；传入 int 会 `TypeError`，不把 `1` 当成 `"1"`。映射后的字母只作为 `recorded_response` 和参考输出，不进入请求。没有 `tools`。

`question_number` 会在不同 passage 上重复，所以样本 id 是 `belebele/{dialect}/{question_number}/{link}`。`link`、`question_number`、`dialect` 和 `ds` 只进 metadata。`ds` 可以是文本或 timestamp，timestamp 写成 UTC ISO-8601。空 passage、空 question、缺任一选项、答案不是 `"1"`–`"4"`，都抛 `ValueError` 或 `TypeError`。

CI 用本地 fixture，不拉 122 个语种。示例见 [examples/belebele.yaml](../examples/belebele.yaml)。本地 JSONL 的 loader split 仍是 `train`。

## `frames`

来源是 [google/frames-benchmark](https://huggingface.co/datasets/google/frames-benchmark)，许可 **Apache-2.0**。场景是多跳事实问答（FRAMES：factuality、retrieval、reasoning）。Hub 只有 config `default`、split `test`，824 行（2026-10-27 datasets-server size）。不并入 `hotpot_qa` 或 `multihop_rag`。

默认 `split: test`。省略时也是 `test`。`split` 只能是 `test`。Hub 没有 train。可选正整数 `max_rows` 按 `source_order` 截断，超出的行跳过，不写成失败请求。不设 `max_rows` 时保留该 split 的全部行。824 行不强制子集门；CLEAR 仍可加 `max_rows`。字段名是大写的 `Prompt` 和 `Answer`，不是 `prompt` / `answer`。

`Prompt` 原样成为单轮 user。`Answer` 只作为 `recorded_response` 和参考输出，不进入请求。没有 `tools`。样本 id 是 `frames/test/{Unnamed: 0}`。`Unnamed: 0` 是 TSV 行号，接受非负整数或数字字符串。这一列缺失时，id 改为 `frames/test/{sha256(Prompt)}`。行号不进入请求，也不写入 metadata。

`wikipedia_link_1` … `wikipedia_link_10` 和 `wikipedia_link_11+` 里的非空文本收成 metadata `wikipedia_links`。这些列是稀疏的，空单元格直接省略，不报错。`wiki_links` 按原样写入 metadata：TSV 里常见的是字符串，已经解析好的字符串列表也接受。`reasoning_types` 只进 metadata。这些字段都不进入请求。插件不请求、不下载、不打开任何 Wikipedia 页面。

空 `Prompt`、缺 `Prompt`、`Answer` 不是非空文本、链接列不是文本，都抛 `ValueError` 或 `TypeError`。

正式加载：

```yaml
dataset: google/frames-benchmark
split: test
```

归档正文放在 Mac SoT `/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/repository/datasets`（仓库内即 `repository/datasets/`，或部署配置的等价路径）。示例见 [examples/frames.yaml](../examples/frames.yaml)。本地 JSONL 的 loader split 仍是 `train`。`examples/data/frames.jsonl` 至少三行 `Prompt` + `Answer`，只说明字段形状，不是 CLEAR 的唯一语料。真实下载和冒烟留在 Mac。

## `longwriter`

来源是 [zai-org/LongWriter-6k](https://huggingface.co/datasets/zai-org/LongWriter-6k)，许可 **Apache-2.0**。场景是超长输出 SFT（OSL）。助手正文可以到约 2.2 万字符，全集约 2k–32k 词，中英都有。Hub 只有 config `default`、split `train`，6000 行，没有 test；原始 `long.jsonl` 约 149MB（2026-10-27）。这和 `longbench_v1` / `longbench_v2` 的长输入（ISL，限制的是 prompt / context）不是同一侧长度。不并入这两个插件，也不并入 `longalpaca`。没有 `max_rows` 或 `max_osl` 时会把整份超长输出收进来，存在内存风险。

默认 `split: train`。省略时也是 `train`。`split` 只能是 `train`。空 settings 不能用：必须给出正整数 `max_rows`，或正整数 `max_osl`，或两者都给。缺这道硬限制时 settings 解析失败。CI 示例必须设置 `max_rows`，并且不超过 200。`max_rows` 按 `source_order` 截断，超出的行在校验前跳过，不写成失败请求。`max_osl` 是助手回复的字符上限（输出长度，不是输入长度）。更长的合法行跳过，不截断、不改写 recorded 文本。结构非法的行仍然报错。

`messages` 是 `{role, content}` 列表。必须非空，至少一条 `user`，并且恰好以一条 assistant 结尾。user 以及其它非 assistant 角色按原顺序进入 outbound messages。这条结尾 assistant 是长回复，只作为 `recorded_response` 和参考输出，不进入 outbound。助手 `content` 不是非空字符串、中间再出现 assistant、或 assistant 后面还有消息，都抛 `ValueError`。没有 `tools`。样本 id 是 `longwriter/{split}/{source_order}`。

正式加载 `dataset: zai-org/LongWriter-6k`、`split: train`，并带上 `max_rows` 或 `max_osl`。若 Hub `load_dataset` 在 `messages` 上 cast 失败，把 `long.jsonl` 落到归档目录，用 Loader `dataset: json` 读取，和 `bfcl` 的本地 JSONL 路径一样。归档正文放在 Mac SoT `/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/repository/datasets`（仓库内即 `repository/datasets/`，或部署配置的等价路径）。示例见 [examples/longwriter.yaml](../examples/longwriter.yaml)。本地 JSONL 的 loader split 仍是 `train`。`examples/data/longwriter.jsonl` 只说明字段形状，不是 CLEAR 的唯一语料。不要把 6000 行超长输出塞进 CI。真实下载和冒烟留在 Mac。

## `helpsteer3`

来源是 [nvidia/HelpSteer3](https://huggingface.co/datasets/nvidia/HelpSteer3)，许可 **CC-BY-4.0**。这是署名许可：使用和再分发须保留归因。它不是 Apache，也不是 MIT。使用和对外分发的合规由使用方负责。场景是有帮助性偏好。不并入 `arena_hard` 或 `wildbench`。

首刀 config 锁定 `preference`。Hub 上还有 `feedback`、`edit`、`edit_quality`、`principle`，传入这些 config 会报错，本插件不实现它们。`preference` 共 40476 行：`train` 38459，`validation` 2017（2026-10-27 datasets-server size）。默认 split 用 Hub 暴露的名字 `validation`，不是 `val` 或 `dev`。省略时也是 `validation`。`train` 必须同时给出正整数 `max_rows`。`validation` 可以不设 `max_rows`；设了则按 `source_order` 截断。

`context` 是 OpenAI Chat 消息列表，成为 outbound `messages`。每条只保留 `role` 和 `content`；`role` 只接受 `system`、`user`、`assistant`，并且至少一条 user。`response1` 和 `response2` 必须是非空文本。两条回复都不进入 outbound，也不同时发出。没有 `tools`。

`overall_preference` 必须是整数 -3 到 3，布尔值和浮点都不接受。分数表：

| overall_preference | recorded |
| --- | --- |
| -3、-2、-1 | `response1` |
| 0 | 由 `on_tie` 决定，默认跳过 |
| +1、+2、+3 | `response2` |

负分固定记录 `response1`，正分固定记录 `response2`。`on_tie` 不改写非零分。`on_tie` 只能是 `skip`、`response1` 或 `response2`，省略时是 `skip`。`skip` 不产生 TurnDraft，也不写成失败请求。`response1` / `response2` 只在分数为 0 时选用对应回复作为 `recorded_response`，另一条仍不进入请求。跳过或选用之前仍校验 context、两条回复、分数、`domain` 和 `language`，非法行照样报错。

`domain`、`language`、原始 `overall_preference` 和 `individual_preference` 只进 metadata。`individual_preference` 按 JSON 值复制；缺省时不写这个键。它不进入请求正文。非 JSON 值抛 `TypeError`。样本 id 是 `helpsteer3/preference/{split}/{source_order}`，其中 index 是 loader 的 `source_order`。metadata 还记录 `chosen`（`response1` 或 `response2`）。许可记为 `cc-by-4.0`。

空 context、缺 user、回复不是非空文本、分数越界，都抛 `ValueError` 或 `TypeError`。

正式加载：

```yaml
dataset: nvidia/HelpSteer3
split: validation
load_kwargs:
  name: preference
```

归档正文放在 Mac SoT `/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/repository/datasets`（仓库内即 `repository/datasets/`，或部署配置的等价路径）。示例见 [examples/helpsteer3.yaml](../examples/helpsteer3.yaml)。本地 JSONL 的 loader split 仍是 `train`。`examples/data/helpsteer3.jsonl` 覆盖负分、正分和零分，只说明字段形状，不是 CLEAR 的唯一语料。

## `cruxeval`

来源是 [cruxeval-org/cruxeval](https://huggingface.co/datasets/cruxeval-org/cruxeval)，许可 **MIT**。场景是已知代码一侧、预测另一侧的输入/输出推理（CRUXEval-O / CRUXEval-I），不是完整题解生成。`livecodebench`、`mbpp`、`bigcodebench` 和 `ds1000` 要的是写出或改写程序；本插件不并入它们，也不在 normalize 里运行代码。Hub 只有 config `default`、split `test`，800 行（2026-10-27），原始文件是 `test.jsonl`。

默认 `split: test`、`mode: predict_output`。省略时也是这两个值。`split` 只能是 `test`。`mode` 只能是 `predict_output` 或 `predict_input`。可选正整数 `max_rows` 按 `source_order` 截断。800 行不强制子集门；CLEAR 仍可加 `max_rows`。

用户消息由任务说明、本行 `code`、以及断言的可见一侧组成。`predict_output` 给出 `code` 和 `input`，要求预测 `output`；金标 `output` 只作为 `recorded_response`。`predict_input` 给出 `code` 和 `output`，要求预测 `input`；金标 `input` 只作为 `recorded_response`。这不是 `facebookresearch/cruxeval` 的 few-shot 模板，也不附加固定示例。没有 `tools`。

`input` 和 `output` 是字符串化的 Python 字面量（例如 `{1: None}`、`[(4, 1)]`）。插件原样嵌入，不调用 `json.loads`，也不调用 `exec` 或 `eval`。`json.loads` 会拒绝这些字面量，不能拿来还原字段。样本 id 是 `cruxeval/test/{id}`。`mode` 只进 metadata，不写进 id，所以两种模式共用同一条样本 id。

空 `code`、空 `input`、空 `output`、缺 `id`，都抛 `ValueError`。

正式加载 `dataset: cruxeval-org/cruxeval`、`split: test`。归档正文放在 Mac SoT `/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/repository/datasets`（仓库内即 `repository/datasets/`，或部署配置的等价路径）。示例见 [examples/cruxeval.yaml](../examples/cruxeval.yaml)。本地 JSONL 的 loader split 仍是 `train`。`examples/data/cruxeval.jsonl` 只说明字段形状，不是 CLEAR 的唯一语料。

## `aimo_validation_aime`

来源是 [AI-MO/aimo-validation-aime](https://huggingface.co/datasets/AI-MO/aimo-validation-aime)，许可 **Apache-2.0**，ungated。场景是 AIME 2022–2024 竞赛题验证集（90 行）。不并入 `math_500` 或 `numinamath_cot`。`math_500` 是 MATH 子集，`numinamath_cot` 是 CoT 题解语料；本插件是带竞赛日期的 AIME 题面。Hub 只有 config `default`、split `train`，90 行。全量 90 行可以进 CI，不要求 streaming。

默认 `split: train`。省略时也是 `train`。`split` 只能是 `train`。可选正整数 `max_rows` 按 `source_order` 截断。

`problem` 原样成为单轮 user。`answer` 和 `solution` 拼进 `recorded_response`，不进入请求，也不写成 outbound assistant。没有 `tools`。normalize 不求解、不执行代码。样本 id 是 `aimo_validation_aime/train/{id}`。`id` 接受非负整数或数字字符串。这一列缺失时，id 改为 `aimo_validation_aime/train/{sha256(problem)}`。`url` 只进 metadata。

空 `problem`、空 `answer`、空 `solution`、非字符串的 `answer`，都抛 `ValueError`。非法 `id` 抛 `TypeError`。

正式加载复用 Loader `hf-datasets`：`dataset: AI-MO/aimo-validation-aime`、`split: train`。归档正文放在 Mac SoT `/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/repository/datasets`（仓库内即 `repository/datasets/`，或部署配置的等价路径）。示例见 [examples/aimo_validation_aime.yaml](../examples/aimo_validation_aime.yaml)。本地 JSONL 的 loader split 仍是 `train`。`examples/data/aimo_validation_aime.jsonl` 至少三行 `problem` + `answer` + `solution`，只说明字段形状，不是 CLEAR 的唯一语料。真实下载 CLEAR 仍须在 Mac 上对归档子集执行；本仓库测试不访问 Hub。

## `codeforces`

来源是 [open-r1/codeforces](https://huggingface.co/datasets/open-r1/codeforces)，许可 **CC-BY-4.0**（[署名许可](https://creativecommons.org/licenses/by/4.0/)，不是 Apache，也不是 MIT）。使用和再分发须保留对 open-r1/codeforces 与 CC BY 4.0 的署名。场景是竞赛题面（title、description、可选的输入输出格式和样例），不是完整题解生成。不并入 `livecodebench`、`mbpp`、`bigcodebench`、`ds1000` 或 `cruxeval`。那些插件要的是写出程序、库调用或输入输出预测；本插件只加载题面。

默认 config `default`、split `test`（约 468 行）。`train`（约 9556 行）允许，但必须带正整数 `max_rows`。`verifiable` 和 `verifiable-prompts` 不在首刀范围。`max_description_chars` 必填，按字符截断过长的 `description`（超长行跳过，不报错）。可选 `include_io`（默认 true）把截断后的 `input_format`、`output_format` 和最多两条 `examples` 放进同一条 user 消息；`max_io_chars` 默认 2000。

**不跑 official_tests。** `official_tests`、`generated_tests`、`generated_checker` 和 `executable` 只在 load/normalize 路径上出现：列表只记条数，`generated_tests` 只保留 Hub 上的非负整数计数，checker 只记是否存在。这些列的正文不进入请求，不进入 metadata，也不执行。`editorial` 只作为 `recorded_response`。`note` 和 `interaction_format` 不进入请求。没有 `tools`。

样本 id 是 `codeforces/{split}/{id}`。`id` 必须是非空字符串。缺失时改为 `sha256(title + description)`。空 `title` 或空 `description` 抛 `ValueError`。测试列类型不对抛 `TypeError`，仍然不执行。

正式加载复用 Loader `hf-datasets`：`dataset: open-r1/codeforces`、config `default`、`split: test`，并带上 `max_description_chars`。不要默认拉全量 train。归档正文放在 Mac SoT `/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/repository/datasets`（仓库内即 `repository/datasets/`，或部署配置的等价路径）。示例见 [examples/codeforces.yaml](../examples/codeforces.yaml)。本地 JSONL 的 loader split 仍是 `train`。`examples/data/codeforces.jsonl` 只说明字段形状，不是 CLEAR 的唯一语料。真实下载 CLEAR 仍须在 Mac 上对归档子集执行；本仓库测试不访问 Hub。

## `aya`

来源是 [CohereForAI/aya_dataset](https://huggingface.co/datasets/CohereForAI/aya_dataset)，许可 **Apache-2.0**，ungated。镜像 `CohereLabs/aya_dataset` 内容相同。场景是人工标注的多语开放指令（约 65 种语言，含中文），用来补 Global-MMLU / Belebele 之外的开放生成。不并入 `global_mmlu` 或 `belebele`。那两个是多语选择题；本插件不是 MCQ。

默认 config `default`、split `test`、`language_code: zho`。`eng` 以及数据集卡里的其它 ISO code 可以显式选择。`language` 是可选的语言名称精确过滤，默认不设。两个条件都设置时必须同时命中。`train` 约 20 万行，必须带 `max_rows`。`test` 约 1750 行，建议再加 `max_rows` 或语言过滤。Hub 另有 config `demographics`（标注者年龄、性别、国家、语言）。**demographics 不加载。** `config: demographics` 在 settings 解析时直接报错。Loader 不要传 `load_kwargs.name: demographics`。

`inputs` 原样成为单轮 user。`targets` 只作为 `recorded_response`，不进入请求。`language` 和 `language_code` 进 metadata。`user_id` 不进入请求，也不进入 metadata。没有 `tools`。样本 id 是 `aya/{split}/{language_code}/{source_order}`。语言不匹配的行跳过；缺 `inputs`、`targets` 非字符串、空 `language_code`，都抛 `ValueError`。

正式加载复用 Loader `hf-datasets`：`dataset: CohereForAI/aya_dataset`、config `default`、`split: test`。归档正文放在 Mac SoT `/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/repository/datasets`（仓库内即 `repository/datasets/`，或部署配置的等价路径）。示例见 [examples/aya.yaml](../examples/aya.yaml)。本地 JSONL 的 loader split 仍是 `train`。`examples/data/aya.jsonl` 至少三行，且含非英语行，只说明字段形状，不是 CLEAR 的唯一语料。真实下载 CLEAR 仍须在 Mac 上对归档子集执行；本仓库测试不访问 Hub。

## `openthoughts`

来源是 [open-thoughts/OpenThoughts-114k](https://huggingface.co/datasets/open-thoughts/OpenThoughts-114k)，许可 **Apache-2.0**，ungated。2026-11-08 Hub API：`gated: false`、`private: false`、likes 940、`downloads` 122327、config `default` / split `train` 113,957 行。场景是数学、科学、代码和谜题的合成推理 CoT。不并入 `numinamath_cot` 或 `openr1_math`。那两个是数学题面；本插件是多领域 `conversations`。

Hub 另有 config `metadata`（`problem`、`deepseek_reasoning`、`test_cases`、`starter_code`）。**metadata 不加载。** `config: metadata` 在 settings 解析时直接报错，避免在 normalize 路径上碰到测试用例。只接受 config `default`、split `train`。`max_rows` 必填。113,957 行、约 1.1 GB parquet，不要默认拉全量。

`conversations` 的 `from` / `value` 转成 OpenAI `messages`。`from` 只能是 `user` 或 `assistant`。非空 `system` 插在最前。全部 assistant 正文留在记录侧：最后一条作为 `recorded_response`，更早的 assistant 只记条数，不进入请求。user 轮次按原顺序进入请求。没有 `tools`。样本 id 是 `openthoughts/train/{source_order}`。`default` 配置没有单独的 id 列。

空 `conversations`、缺 user、`from` 不是 user/assistant、空 `value`，都抛 `ValueError`。条目不是对象抛 `TypeError`。

正式加载复用 Loader `hf-datasets`：`dataset: open-thoughts/OpenThoughts-114k`、config `default`、`split: train`，并带上 `max_rows`。归档正文是 `repository/datasets/openthoughts.jsonl`（Mac SoT `/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/repository/datasets`）。示例见 [examples/openthoughts.yaml](../examples/openthoughts.yaml)。`examples/data/openthoughts.jsonl` 只说明字段形状，不是 CLEAR 的唯一语料。本仓库测试不访问 Hub。

## `openr1_math`

来源是 [open-r1/OpenR1-Math-220k](https://huggingface.co/datasets/open-r1/OpenR1-Math-220k)，许可 **Apache-2.0**，ungated。2026-11-08 Hub API：`gated: false`、`private: false`、likes 820、`downloads` 99569。config `default` / split `train` 93,733 行。`all` 225,129 行，`extended` 131,396 行。场景是 NuminaMath 1.5 题目上、经 Math Verify 或 Llama 裁判核过的 DeepSeek R1 推理轨迹。不并入 `numinamath_cot`。那个插件记录的是 `solution`；本插件记录的是 `generations`。

只接受 config `default`、split `train`。`all` 和 `extended` 在 settings 解析时直接报错。`max_rows` 必填。`default` 约 2.1 GB parquet，不要默认拉全量。

非空 `problem` 成为单轮 user。`problem` 为空时，改用 `messages` 里第一条 `role: user` 的 `content`。第一条非空 `generations` 作为 `recorded_response`。其余 generation 只记 `generations_count`，正文不进入请求，也不进入 metadata。`solution`、`answer` 和 `messages` 里的 assistant 不进入请求，也不执行。没有 `tools`。`problem_type`、`question_type`、`source`、`correctness_count` 可以进 metadata。样本 id 是 `openr1_math/train/{uuid}`。缺 `uuid` 时改为 `sha256(prompt)`。

没有可用的 problem 或 user 消息时抛 `ValueError`。`generations` 不是字符串列表、`uuid` 不是文本，抛 `TypeError`。

正式加载复用 Loader `hf-datasets`：`dataset: open-r1/OpenR1-Math-220k`、config `default`、`split: train`，并带上 `max_rows`。归档正文是 `repository/datasets/openr1_math.jsonl`。示例见 [examples/openr1_math.yaml](../examples/openr1_math.yaml)。`examples/data/openr1_math.jsonl` 只说明字段形状，不是 CLEAR 的唯一语料。本仓库测试不访问 Hub。

## `opencodereasoning`

来源是 [nvidia/OpenCodeReasoning](https://huggingface.co/datasets/nvidia/OpenCodeReasoning)，许可 **CC-BY-4.0**（[署名许可](https://creativecommons.org/licenses/by/4.0/)，不是 Apache，也不是 MIT）。使用和再分发须保留对 nvidia/OpenCodeReasoning 与 CC BY 4.0 的署名。2026-11-08 Hub API：`gated: false`、`private: false`、likes 576、`downloads` 20171。场景是竞赛编程上的合成推理，卡片写明 735,255 条 Python 样本。`split_0` 567,850 行，`split_1` 167,405 行，两者相加就是 735,255。不并入 `codeforces`、`livecodebench` 或 `opencode_instruct`。`codeforces` 只加载题面；本插件加载的是带来推理轨迹的 `input` / `output`。

**Hub 没有名为 `default` 的 config。** 这和「优先 default」的笔记不一致，以数据集卡为准。可选 config 是 `split_0`（默认）或 `split_1`。split 名必须和 config 相同：`split_0` 或 `split_1`。`split_1` 比 `split_0` 多一列字符串 `index`。`max_rows` 和 `difficulty` 都必填。`difficulty` 是精确字符串过滤，卡片没有封闭枚举。2026-11-08 Dataset Viewer 的 `split_0` 第 0 行是 `UNKNOWN_DIFFICULTY`。

`input` 原样成为单轮 user。`output` 只作为 `recorded_response`。**不执行 `solution`。** `solution` 只在非空时把 `solution_present: true` 写入 metadata，正文不进入请求，也不进入 metadata。行上的 `license` 列记为 `source_license`；数据集许可仍是 `cc-by-4.0`。`source`、行内 `dataset`（记为 `source_dataset`）、行内 `split`（记为 `source_split`）和 `index` 可以进 metadata。没有 `tools`。样本 id 是 `opencodereasoning/{split}/{id}`。难度不匹配的行跳过。

空 `input`、空 `output`、空 `id`、空 `difficulty` 抛 `ValueError`。`solution` 不是文本抛 `TypeError`，仍然不执行。

正式加载复用 Loader `hf-datasets`：`dataset: nvidia/OpenCodeReasoning`、config `split_0`、`split: split_0`，并带上 `max_rows` 和 `difficulty`。归档正文是 `repository/datasets/opencodereasoning.jsonl`。示例见 [examples/opencodereasoning.yaml](../examples/opencodereasoning.yaml)。`examples/data/opencodereasoning.jsonl` 只说明字段形状，不是 CLEAR 的唯一语料。本仓库测试不访问 Hub。

## `opencode_instruct`

来源是 [nvidia/OpenCodeInstruct](https://huggingface.co/datasets/nvidia/OpenCodeInstruct)，许可 **CC-BY-4.0**（[署名许可](https://creativecommons.org/licenses/by/4.0/)，不是 Apache，也不是 MIT）。使用和再分发须保留对 nvidia/OpenCodeInstruct 与 CC BY 4.0 的署名。2026-11-08 Hub API：`gated: false`、`private: false`、likes 120、`downloads` 51738、5,000,000 行。场景是大规模代码指令微调。不并入 `opencodereasoning` 或 `instructcoder`。本插件按 `domain` 取子集，并且不跑单元测试。

**Hub 没有名为 `default` 的 config。** 唯一的 config 和 split 都叫 `train`。这和「优先 default」的笔记不一致，以数据集卡为准。`config` 和 `split` 都必须是 `train`。`max_rows` 和 `domain` 都必填。`domain` 是精确字符串过滤。2026-11-08 Dataset Viewer 的第 0 行是 `generic`。5,000,000 行、约 6.9 GB parquet，不要默认拉全量。

`input` 原样成为单轮 user。`output` 只作为 `recorded_response`。**不执行 `unit_tests`。** 卡片上 `unit_tests`、`tests_execution_status` 和 `llm_judgement` 的 dtype 都是 string；Dataset Viewer 把其中的 JSON 文本渲染成了 list。插件接受 string，也接受已经解开的 list，但只记 `unit_tests_present`、`tests_execution_status_present`、`llm_judgement_present`。这些正文不进入请求，也不进入 metadata，也不解析后执行。`generation_algorithm` 和 `average_test_score` 在是非空文本时进 metadata。没有 `tools`。样本 id 是 `opencode_instruct/train/{id}`。`domain` 不匹配的行跳过。

空 `input`、空 `output`、空 `id`、空 `domain` 抛 `ValueError`。`unit_tests` 既不是文本也不是 list 时抛 `TypeError`，仍然不执行。

正式加载复用 Loader `hf-datasets`：`dataset: nvidia/OpenCodeInstruct`、config `train`、`split: train`，并带上 `max_rows` 和 `domain`。归档正文是 `repository/datasets/opencode_instruct.jsonl`。示例见 [examples/opencode_instruct.yaml](../examples/opencode_instruct.yaml)。`examples/data/opencode_instruct.jsonl` 只说明字段形状，不是 CLEAR 的唯一语料。本仓库测试不访问 Hub。

四个插件的真实下载共用一个 Mac / flag 闸门，写到上面的归档文件名，默认每个数据集 8 行。CI 不设置该变量，因此不会访问 Hub。在 Darwin 上：

```bash
PERF_BENCHMARK_DIG_2026_11_08_DOWNLOAD=1 uv run pytest tests/normalization/test_dataset_dig_2026_11_08.py::test_flagged_hub_download_archives_subset -q
```

已经落盘的子集用 `PERF_BENCHMARK_DIG_2026_11_08_ARCHIVE` 指向归档目录再跑 `test_flagged_archive_normalizes_local_rows_without_hub`，这一步只读本地 JSONL。正文不进 Git，见 [本地语料资源](../repository/datasets/README.md)。

2026-11-08 ModelScope 抽查： [open-r1/OpenR1-Math-220k](https://www.modelscope.cn/datasets/open-r1/OpenR1-Math-220k)、[nv-community/OpenCodeReasoning](https://modelscope.cn/datasets/nv-community/OpenCodeReasoning)、[nv-community/OpenCodeInstruct](https://modelscope.cn/datasets/nv-community/OpenCodeInstruct) 有同名数据集页。没有查到与 Hub `open-thoughts/OpenThoughts-114k` 相同的仓库；[open-r1/OpenThoughts-114k-math](https://modelscope.cn/datasets/open-r1/OpenThoughts-114k-math) 是另一份数据。加载仍走 Hugging Face 上的四个来源 URL，不改走 ModelScope。

## `agenttrove`

来源是 [open-thoughts/AgentTrove](https://huggingface.co/datasets/open-thoughts/AgentTrove)，许可 **Apache-2.0**，ungated。2026-11-09 Hub API：`gated: false`、`private: false`、likes 206、`downloads` 9026。README 写 1,696,847 行。Dataset Viewer 的 config 是 `default`、split `train`，21 列，38 个 parquet，约 19.6 GB。场景是大规模 agent 轨迹。不并入 `terminalbench_traj` 或 `nemotron_agentic`。那两个是另一套轨迹；本插件读的是 terminus-2 的 `conversations`。

数据集卡的 Schema 小节把轨迹列写成 `messages`，并提到 `reward` 和 `task_id`。2026-11-09 对 `data/train-00001-of-00038.parquet` 的 footer 读到的列是 `conversations`（`list<struct<content: string, role: string>>`），以及 `agent`、`model`、`date`、`task`、`episode`、`run_id`、`trial_name`、`model_provider`、`original_source`、`original_teacher`、`result`、`trace_source`、`path`、`task_binary`、`instruction`、`verifier_output`、`ground_truth`、`judgment`、`__index_level_0__`、`split`。没有名为 `tools`、`messages`、`reward` 或 `task_id` 的列。插件以 parquet 列为准。`config` 和 `split` 都只能是 `default` / `train`。`max_rows` 必填。约 19.6 GB，不要默认拉全量。

`conversations` 的 `role` / `content` 转成 OpenAI `messages`。`user` 保持 user，`assistant` 保持 assistant，terminus-2 的 `agent` 收成 assistant，`system` 保持 system。最后一条 assistant 作为 `recorded_response`，更早的轨迹轮次留在请求里，正文不执行。`tool` 只有带非空 `tool_call_id` 时才进入请求；没有 id 的 tool 轮次只记 `held_tool_messages`，正文不进入请求，也不进入 metadata。必须至少有一条 user。**不执行命令、`task_binary`、verifier、ground truth 或 judgment。** 这些字段只在非空时把 `*_present: true` 写入 metadata。`instruction` 同样不进入请求。`original_source`、`original_teacher`、`result`、`task`、`episode`、`trial_name`、`model`、`agent` 可以进 metadata。没有 `tools` 列时请求不带 `tools`。若某一行确实带了非空 `tools`，参数类型按 OpenAI JSON Schema 收口：`dict` → `object`，`float` → `number`，`list` → `array`。样本 id 是 `agenttrove/train/{source_order}`。

空 `conversations`、未知 role、空 content、缺 user，都抛错。未知参数类型抛 `ValueError`，仍然不执行。

正式加载复用 Loader `hf-datasets`：`dataset: open-thoughts/AgentTrove`、config `default`、`split: train`，并带上 `max_rows`。归档正文是 `repository/datasets/agenttrove.jsonl`。示例见 [examples/agenttrove.yaml](../examples/agenttrove.yaml)。`examples/data/agenttrove.jsonl` 只说明字段形状，不是 CLEAR 的唯一语料。本仓库测试不访问 Hub。CLEAR 键是 `agenttrove_norm`。本批不是 Formal，也不记录 live pass。

## `pubmedqa`

来源是 [qiaojin/PubMedQA](https://huggingface.co/datasets/qiaojin/PubMedQA)，许可 **MIT**，ungated。2026-11-09 Hub API：`gated: false`、`private: false`、likes 359、`downloads` 49916。三个 config 都只有 split `train`：`pqa_labeled` 1,000 行、5 列、约 1.1 MB；`pqa_artificial` 211,269 行；`pqa_unlabeled` 61,249 行、4 列，没有 `final_decision`。`pqa_labeled` 的 `context` 还多了 `reasoning_required_pred` 和 `reasoning_free_pred`。场景是带摘要上下文的生物医学 yes/no/maybe 问答。不并入 `hotpot_qa` 或 `frames`。

默认 config 是 `pqa_labeled`。这 1,000 行可以不设 `max_rows`。`pqa_artificial` 和 `pqa_unlabeled` 必须设 `max_rows`。`split` 只能是 `train`。

`question` 成为 user。`context.contexts` 按原顺序用空行拼进同一条 user，作为 RAG 上下文。`labels`、`meshes` 和两种 reasoning pred 不进入请求，也不进入 metadata。`long_answer` 只作为 `recorded_response`。`final_decision` 只作为 metadata 里的短标签；`pqa_unlabeled` 可以没有它。两者都不进入请求。没有 `tools`。样本 id 是 `pubmedqa/{config}/{pubid}`。

空 `question`、空 `long_answer`、空的 `context.contexts` 抛 `ValueError`。`pubid` 不是整数抛 `TypeError`。

正式加载复用 Loader `hf-datasets`：`dataset: qiaojin/PubMedQA`、`load_kwargs.name: pqa_labeled`、`split: train`。归档正文是 `repository/datasets/pubmedqa.jsonl`。示例见 [examples/pubmedqa.yaml](../examples/pubmedqa.yaml)。`examples/data/pubmedqa.jsonl` 只说明字段形状，不是 CLEAR 的唯一语料。本仓库测试不访问 Hub。CLEAR 键是 `pubmedqa_norm`。

## `chinese_r1`

来源是 [Congliu/Chinese-DeepSeek-R1-Distill-data-110k](https://huggingface.co/datasets/Congliu/Chinese-DeepSeek-R1-Distill-data-110k)，许可 **Apache-2.0**，ungated。2026-11-09 Hub API：`gated: false`、`private: false`、likes 804、`downloads` 2550。Dataset Viewer 是 config `default`、split `train`、110,000 行、8 列。仓库文件是 `distill_r1_110k.jsonl`。2026-11-09 读到的首行键是 `input`、`content`、`reasoning_content`、`repo_name`、`prompt_tokens_len`、`content_tokens_len`、`reasoning_content_tokens_len`、`score`。场景是中文 R1 蒸馏轨迹，含数学和通用题。不并入 `openr1_math`。那一份是英文已验证数学；本插件是中文 `input` / `content` / `reasoning_content`。

只接受 config `default`、split `train`。`max_rows` 必填。110,000 行不要默认拉全量。

`input` 原样成为单轮 user。`content` 和 `reasoning_content` 只作为 `recorded_response`：reasoning 非空时写在 content 前面，中间空一行。两者都不进入请求，也不进入 metadata 正文；非空 reasoning 只记 `reasoning_present: true`。`repo_name` 和四个整数字段可以进 metadata。没有 `tools`。样本 id 是 `chinese_r1/train/{source_order}`。

空 `input` 或空 `content` 抛 `ValueError`。计数字段不是整数抛 `TypeError`。

正式加载复用 Loader `hf-datasets`：`dataset: Congliu/Chinese-DeepSeek-R1-Distill-data-110k`、config `default`、`split: train`，并带上 `max_rows`。归档正文是 `repository/datasets/chinese_r1.jsonl`。示例见 [examples/chinese_r1.yaml](../examples/chinese_r1.yaml)。`examples/data/chinese_r1.jsonl` 只说明字段形状，不是 CLEAR 的唯一语料。本仓库测试不访问 Hub。CLEAR 键是 `chinese_r1_norm`。

## `qasper`

来源是 [allenai/qasper](https://huggingface.co/datasets/allenai/qasper)，许可 **CC-BY-4.0**（[署名许可](https://creativecommons.org/licenses/by/4.0/)，不是 Apache，也不是 MIT）。使用和再分发须保留对 allenai/qasper 与 CC BY 4.0 的署名。Hugging Face 数据集卡是许可来源。2026-11-09 Hub API：`gated: false`、`private: false`、likes 126、`downloads` 7837。数据集卡和 `dataset_infos.json` 里唯一的 config 叫 `qasper`。split 是 `train` 888 篇、`validation` 281 篇、`test` 416 篇。2026-11-09 对公开 validation parquet 数了 `qas.question`，281 篇展开成 1,005 个问题。这是 schema 行数，不是 CLEAR，也不是 live pass。场景是 NLP 论文上的长文档问答。不并入 `longbench_v2`。

默认 split 是 `validation`。`config` 必须是 `qasper`。`max_context_chars` 必填。`max_rows` 可选，按论文行而不是按问题截断。

每篇论文按 `qas.question` 展开成独立 session。标题、摘要和 `full_text` 先拼成文档，截到 `max_context_chars`，再把问题接在后面。问题本身不截。`free_form_answer` 优先，否则用 `extractive_spans`，否则用 `yes_no`，否则在 `unanswerable` 时记录 `unanswerable`。第一条能用的答案作为 `recorded_response`。`evidence`、`highlighted_evidence` 和 `figures_and_tables` 不进入请求，也不进入 metadata。没有 `tools`。样本 id 是 `qasper/{split}/{id}/{question_id}`。

空标题、空问题、空 `question_id`、对不齐的 section 抛错。`config: default` 在 settings 解析时直接报错。

主分支仓库里有 `qasper.py`。当前 `datasets`（5.1.1.dev0）遇到加载脚本会直接失败：`Dataset scripts are no longer supported, but found qasper.py`。`trust_remote_code` 不能再打开这个脚本。脚本无关的加载走 Hub parquet 导出 revision `refs/convert/parquet`。该 revision 没有 `qasper.py`，文件是 `qasper/train`、`qasper/validation`、`qasper/test` 的 parquet。这个 revision 没有数据集卡，所以 `load_dataset` 只提供 builder config `default`。传入 name `qasper` 会报 `BuilderConfig 'qasper' not found`。

插件自己的 `config` 仍然必须是 `qasper`。`config: default` 在 normalization settings 里直接报错。那是插件设置，不是上面的 datasets builder 名。

正式加载复用 Loader `hf-datasets`：`dataset: allenai/qasper`、`split: validation`、`load_kwargs.revision: refs/convert/parquet`。不要传 `load_kwargs.name: qasper`。并带上 `max_context_chars`。归档正文是 `repository/datasets/qasper.jsonl`。示例见 [examples/qasper.yaml](../examples/qasper.yaml)。`examples/data/qasper.jsonl` 只说明字段形状，不是 CLEAR 的唯一语料。本仓库测试不访问 Hub。CLEAR 键是 `qasper_norm`。这次没有在 CA 上跑 Mac/flag 的 8 行 CLEAR 下载。

## `codefeedback`

来源是 [m-a-p/CodeFeedback-Filtered-Instruction](https://huggingface.co/datasets/m-a-p/CodeFeedback-Filtered-Instruction)，许可 **Apache-2.0**，ungated。2026-11-09 Hub API：`gated: false`、`private: false`、likes 225、`downloads` 22443。Dataset Viewer 是 config `default`、split `train`、156,500 行、4 列、约 175 MB。卡片的 `size_categories` 写成 `10K<n<100K`，行数以 Viewer 的 156.5K 为准。2026-11-09 读到的首行键是 `query`、`answer`、`resource`、`lang`。场景是中等规模的代码指令。不并入 `opencode_instruct` 或 `instructcoder`。**不执行 `answer` 里的代码。**

只接受 config `default`、split `train`。`max_rows` 必填。`lang` 可选，是精确字符串过滤；不设就保留全部语言。156,500 行不要默认拉全量。

`query` 原样成为单轮 user。`answer` 只作为 `recorded_response`。正文不进入请求，也不执行。`resource` 和 `lang` 可以进 metadata。没有 `tools`。样本 id 是 `codefeedback/train/{source_order}`。`lang` 不匹配的行跳过。

空 `query` 或空 `answer` 抛 `ValueError`。

正式加载复用 Loader `hf-datasets`：`dataset: m-a-p/CodeFeedback-Filtered-Instruction`、config `default`、`split: train`，并带上 `max_rows`。归档正文是 `repository/datasets/codefeedback.jsonl`。示例见 [examples/codefeedback.yaml](../examples/codefeedback.yaml)。`examples/data/codefeedback.jsonl` 只说明字段形状，不是 CLEAR 的唯一语料。本仓库测试不访问 Hub。CLEAR 键是 `codefeedback_norm`。

五个插件的真实下载共用一个 Mac / flag 闸门，写到上面的归档文件名，默认每个数据集 8 行。CI 不设置该变量，因此不会访问 Hub。在 Darwin 上：

```bash
PERF_BENCHMARK_DIG_2026_11_09_DOWNLOAD=1 uv run pytest tests/normalization/test_dataset_dig_2026_11_09.py::test_flagged_hub_download_archives_subset -q
```

已经落盘的子集用 `PERF_BENCHMARK_DIG_2026_11_09_ARCHIVE` 指向归档目录再跑 `test_flagged_archive_normalizes_local_rows_without_hub`，这一步只读本地 JSONL。正文不进 Git，见 [本地语料资源](../repository/datasets/README.md)。这次仓库里的测试没有跑 live Hub 下载，也不把 fixture 当成 CLEAR 的唯一语料。

2026-11-09 ModelScope API 抽查： [open-thoughts/AgentTrove](https://www.modelscope.cn/datasets/open-thoughts/AgentTrove) 许可 apache-2.0；[liucong/Chinese-DeepSeek-R1-Distill-data-110k](https://www.modelscope.cn/datasets/liucong/Chinese-DeepSeek-R1-Distill-data-110k) 是卡片上的镜像，许可 Apache License 2.0；[m-a-p/CodeFeedback-Filtered-Instruction](https://www.modelscope.cn/datasets/m-a-p/CodeFeedback-Filtered-Instruction) 许可 apache-2.0。[allenai/qasper](https://www.modelscope.cn/datasets/allenai/qasper) 把许可写成了 Apache License 2.0，与 Hugging Face 卡的 CC-BY-4.0 不一致，以 Hugging Face 卡为准。`qiaojin/PubMedQA` 在 ModelScope API 上是 404；[knowledgator/PubmedQA](https://www.modelscope.cn/datasets/knowledgator/PubmedQA) 是另一个仓库，许可写成 Apache License 2.0，不是这份 MIT 数据。加载仍走 Hugging Face 上的五个来源 URL，不改走 ModelScope。

