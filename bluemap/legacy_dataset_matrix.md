# Legacy Dataset Registration Matrix

历史审计矩阵覆盖 26 个 dataset 名称。新版不复制旧全局可变 registry，而是在 canonical
配置边界将保留名称解析为显式 adapter，并在 Run 前冻结；退役名称则给出迁移错误。

| Status | Count | Old registry names |
|---|---:|---|
| `implemented` | 18 | `alpaca`, `gsm8k`, `humaneval`, `longbench_v1`, `math500`, `mbpp`, `mt-bench`, `multiturn-loogle`, `multiturn-sharegpt`, `multiturn-synthetic`, `openai-messages`, `openqa`, `random-audio`, `random-mm`, `random-rerank`, `shakespeare`, `sharegpt`, `synthetic` |
| `retired` | 8 | `code-review`, `costrict`, `filtered`, `jsonkv`, `mediway`, `sale-agent`, `sznsh`, `time-replay`；内部格式先离线转换为 `openai-messages`；历史 completion 使用 `openai-completions`，回放行为由 workload/selector/orderer 表达 |

12 个普通名称分别落到 `mapped-chat`、`conversation-recipe` 或专用 typed adapter。6 个 synthetic/random 名称由 legacy adapter 在 Run 前生成内容寻址的有界 `synthetic-token` manifest，再落到现有 chat/conversation/rerank/image/audio reader；不会恢复 import-time registry 或无界内存生成。测试逐项验证 mapping、manifest 和 prefix pool，而不是只验证 parser 接受名称。

旧 `DATASET_PATHS` 中的 `chatrag-per-turn`、`chatrag-multiturn` 等路径别名不是 registry 项；legacy adapter 另有行为测试，将它们映射到 `openai-messages` 或 `openai-conversation` recipe。`shakespeare` 在给出语料路径时以分块 corpus 读取；缺省时使用确定性 tokenizer token 生成，避免依赖安装目录。

真实数据验证见 `coverage_audit.md`：OpenQA 3293 units 和 OpenAI-messages SWE-Bench 9600 units 均为 0 rejected，并使用磁盘型 prepared store。
