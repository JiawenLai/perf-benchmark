# 数据集 Normalization 目录

2026-10-20 日更的五个数据集各有一个 Normalization Plugin。Normalization 之间不共享数据集语义库。加载复用 Loader `hf-datasets`；BFCL 官方 Hub `load_dataset` 不可用，改为本地 JSONL。

| plugin id | 场景 | 来源 | 许可 |
| --- | --- | --- | --- |
| `bfcl` | agent / tools | [gorilla-llm/Berkeley-Function-Calling-Leaderboard](https://huggingface.co/datasets/gorilla-llm/Berkeley-Function-Calling-Leaderboard) | Apache-2.0 |
| `swebench_verified` | agent / aicoding | [SWE-bench/SWE-bench_Verified](https://huggingface.co/datasets/SWE-bench/SWE-bench_Verified) | 上游仓库 [SWE-bench/SWE-bench](https://github.com/SWE-bench/SWE-bench) 为 MIT。Hugging Face 数据集卡未填写 license 字段 |
| `longbench_v2` | rag / long-context | [THUDM/LongBench-v2](https://huggingface.co/datasets/THUDM/LongBench-v2) | Apache-2.0 |
| `livecodebench` | coding | [livecodebench/code_generation_lite](https://huggingface.co/datasets/livecodebench/code_generation_lite) | 数据集卡 frontmatter 为 `cc`。加载脚本与 [LiveCodeBench/LiveCodeBench](https://github.com/LiveCodeBench/LiveCodeBench) 仓库声明 MIT。再分发前同时核对这两处 |
| `instructcoder` | aicoding / 投机解码 | [likaixin/InstructCoder](https://huggingface.co/datasets/likaixin/InstructCoder) | Hugging Face 数据集卡未声明 license（2026-10-20 核对）。再分发前需自行确认 |

示例配置在 `examples/`，对应 `pipeline.normalization.plugin`。样例 JSONL 只说明字段形状，不是官方全集。

## `bfcl`

首刀只接受 `subset: simple` 或 `subset: live_simple`。一行里的 `question` 必须是单轮 user 消息，`function` 文档包成 OpenAI `tools`。`id` 必须以该子集前缀开头（`simple_` 或 `live_simple_`）。

参数按 BFCL 官方类型表转换为 JSON Schema：根参数为 `object`，`dict`、`list` / `tuple`、`float`、`bool` 等类型在 `properties`、`items` 和 `additionalProperties` 中递归转换；默认值和枚举中的字面内容保持原样。未知类型及非对象根参数在准备阶段报错，不将无效类型发给服务。

官方类别文件是按行 JSON，扩展名却是 `.json`。数据集卡写明不要对 Hub 仓库调用 `load_dataset`。把 `BFCL_v3_simple.json` 或 `BFCL_v3_live_simple.json` 复制成 `.jsonl` 后，用 Loader `dataset: json` 读取。本仓库会把以 `{` 开头的 `.json` 当成单个 JSON 对象，因此真实文件必须使用 `.jsonl` 后缀。

## `swebench_verified`

`problem_statement` 截断到 `max_chars` 后成为单轮 user。`patch`、`test_patch` 和 `eval_script` 不进入请求。Verified 全集约 500 行，Hub split 为 `test`。示例使用本地 JSONL；正式运行把 `dataset` 设为 `SWE-bench/SWE-bench_Verified`、`split` 设为 `test`。

## `longbench_v2`

`context`、`question` 和四个选项组成一条长 prompt，`answer` 只作为参考输出。`max_context_chars` 丢掉更长的 context；留下的 context 再截到 `truncate_chars`。`truncate_chars` 不能大于 `max_context_chars`。全集 503 行，Hub `load_dataset('THUDM/LongBench-v2', split='train')`。

## `livecodebench`

`version_tag` 必须是 `release_v1` … `release_v6` 之一。`limit` 是 100 到 200，只保留 `source_order` 小于该值的题。题面、标题和可选 starter code 组成 coding prompt；`private_test_cases` 不进入请求。

当前 `datasets` 不再执行仓库里的加载脚本。按钉住的 release 选择 JSONL：`release_v1` 只用 `test.jsonl`，`release_v2` 追加 `test2.jsonl`，直到 `release_v6` 包含 `test.jsonl` … `test6.jsonl`。用 Loader `dataset: json` 指向这些 `.jsonl`。

## `instructcoder`

`instruction` 与可选 `input` 组成 user，`output` 作为参考答案。`limit` 是 200 到 500，只保留前面的源行。Hub 文件是 `train.json` / `valid.json`，可用 `dataset: likaixin/InstructCoder`。
