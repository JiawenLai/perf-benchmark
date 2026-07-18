# Legacy Dataset Registration Matrix

旧版通过 import-time decorator 暴露 25 个唯一 dataset registry 名称。新版不复制这个全局可变 registry，而是在 legacy adapter 中把名称翻译为蓝图 D16 要求的显式 adapter/recipe mapping，并在 Run 前冻结。

| Status | Count | Old registry names |
|---|---:|---|
| `implemented` | 19 | `alpaca`, `code-review`, `costrict`, `filtered`, `gsm8k`, `humaneval`, `jsonkv`, `longbench_v1`, `math500`, `mbpp`, `mediway`, `mt-bench`, `multiturn-loogle`, `multiturn-sharegpt`, `openai-messages`, `openqa`, `sharegpt`, `sznsh`, `time-replay` |
| `retired` | 6 | `multiturn-synthetic`, `random-audio`, `random-mm`, `random-rerank`, `shakespeare`, `synthetic` |

19 个保留名称分别落到 `mapped-chat`、`conversation-recipe` 或专用 typed adapter。测试逐项验证 mapping，而不是只验证 parser 接受名称。

6 个名称的旧行为依赖运行时隐式生成、内置默认语料或随机媒体资产。它们不再从 legacy config 静默构造，迁移方式是显式配置有版本的 `synthetic-token` manifest，或提供已生成的 bounded dataset。新版仍支持 synthetic text/token、多轮、rerank、image 和 audio workload，但入口和可复现性契约不同，因此这里记为 `retired`，不是等价兼容。

旧 `DATASET_PATHS` 中的 `chatrag-per-turn`、`chatrag-multiturn` 等路径别名不是 registry 项；legacy adapter 另有行为测试，将它们映射到 `openai-messages` 或 `openai-conversation` recipe。自动根据内置安装目录选择数据文件已退役，用户必须提供显式路径。

真实数据验证见 `coverage_audit.md`：OpenQA 3293 units 和 OpenAI-messages SWE-Bench 9600 units 均为 0 rejected，并使用磁盘型 prepared store。
